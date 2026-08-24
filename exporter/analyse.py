"""Analyse croisée : à quoi sert chaque élément, et qui en dépend.

Travaille hors ligne sur un export existant et écrit une section `11-analyse/`.
L'export statique n'est pas modifié : l'analyse reste optionnelle et rejouable.

La structure des fiches reprend celle d'une documentation déjà éprouvée à la
main — rôle fonctionnel, sous-modules, agrégé par, commandes — et la convention
de référence qui va avec :

    Nom de commande, `#[Pièce][Équipement][Commande]#`, `#1234#`

Le code des scénarios n'est pas reproduit : il est déjà commenté dans l'export
statique, vers lequel chaque fiche renvoie. Ce qui est documenté ici, c'est le
scénario *en tant que tel* : ce qui le déclenche, ce qu'il lit, ce qu'il pilote.
"""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml

from . import graphe as g
from . import role as r
from .markdown import NA, definition_list, front_matter, heading, slug, table

DIR = "11-analyse"
# Les blocs injectés sont délimités : une nouvelle exécution remplace le bloc
# précédent au lieu de l'empiler. Des commentaires HTML plutôt qu'un titre,
# pour ne pas dépendre d'un intitulé que l'on pourrait vouloir changer.
MARQUE_DEBUT = "<!-- analyse:debut -->"
MARQUE_FIN = "<!-- analyse:fin -->"
RELATIONS = {
    "calcul": "calculé depuis", "reflet": "reflète", "declencheur": "déclenché par",
    "lit": "lit", "agit": "agit sur", "ecrit": "écrit", "lance": "lance",
    "surveille": "surveille", "affiche": "affiche", "configuration": "référence",
}


# --------------------------------------------------------------------------- #
#  Point d'entrée
# --------------------------------------------------------------------------- #
def executer(racine: Path, intentions: Path | None = None, log=print,
             redacteur=None, limite: int = 0, confidentialite=None) -> dict:
    racine = Path(racine)
    modele = g.construire(g.charger(racine))
    log(f"modèle : {len(modele.equipements)} équipements, {len(modele.commandes)} commandes, "
        f"{len(modele.scenarios)} scénarios, {len(modele.variables)} variables")
    profondeurs = r.profondeur_abstraction(modele)
    textes = _charger_intentions(intentions, log)
    roles = {eq: r.phrase(modele, eq, profondeurs) for eq in modele.equipements}
    log(f"graphe : {len(modele.aretes)} dépendances, {len(modele.anomalies)} points d'attention")

    llm, comprehension, depense = {}, None, None
    if redacteur is not None:
        from . import enrichissement

        from .llm import LlmIndisponible

        # Une rédaction qui s'arrête ne doit pas emporter l'analyse : le graphe, les
        # rôles déduits et les pages transverses valent par eux-mêmes, et les fiches
        # déjà rédigées avant l'incident sont conservées.
        try:
            resultat = enrichissement.rediger(modele, roles, profondeurs, redacteur,
                                              limite=limite, log=log,
                                              confidentialite=confidentialite)
        except LlmIndisponible as exc:
            log(f"✗ rédaction interrompue : {exc}")
            log("  l'analyse se termine sans prose ; les rôles déduits sont conservés")
            resultat = {"textes": {}, "globale": None,
                        "depense": redacteur.depense.resume(redacteur.modele)}
        llm = resultat["textes"]
        comprehension = resultat["globale"]
        depense = resultat["depense"]
        log(f"rédaction : {len(llm)} textes, "
            f"{depense['appels']} appel(s), "
            f"{depense['servis_par_le_cache_disque']} servi(s) par le cache, "
            f"coût estimé {depense['cout_estime_usd']} $")

    ecrits, injectes = [], 0
    for eq_id in modele.equipements:
        if _enrichir_equipement(racine, modele, eq_id, roles, profondeurs, textes, llm):
            injectes += 1
    for sc_id in modele.scenarios:
        if _enrichir_scenario(racine, modele, sc_id, textes, llm):
            injectes += 1
    if _enrichir_variables(racine, modele, textes, llm):
        injectes += 1
    if comprehension:
        (racine / "00-systeme").mkdir(parents=True, exist_ok=True)
        (racine / "00-systeme" / "comprehension.md").write_text(
            front_matter({"type": "comprehension-installation"})
            + "# Compréhension de l'installation\n\n"
            + "Synthèse rédigée à partir du graphe de dépendances complet : "
            + "organisation, sous-systèmes, conventions et dépendances critiques.\n\n"
            + comprehension.strip() + "\n", encoding="utf-8")
        ecrits.append("00-systeme/comprehension.md")
    ecrits.append(_page_chaines(racine, modele, roles, profondeurs))
    ecrits.append(_page_attention(racine, modele, roles))
    ecrits.append(_export_graphe(racine, modele, roles))
    ecrits.append(_export_csv(racine, modele))
    ecrits.append(_gabarit_intentions(racine, modele, roles))
    ecrits.append(_page_index(racine, modele, roles, profondeurs, textes))

    return {
        "equipements": len(modele.equipements),
        "scenarios": len(modele.scenarios),
        "dependances": len(modele.aretes),
        "points_attention": len(modele.anomalies),
        "fiches_enrichies": injectes,
        "textes_rediges": len(llm),
        "intentions_reprises": sum(len(v) for v in textes.values()),
        "fichiers_transverses": len([e for e in ecrits if e]),
        **({"depense": depense} if depense else {}),
    }


# --------------------------------------------------------------------------- #
#  Injection dans les fiches statiques
# --------------------------------------------------------------------------- #
def _injecter(chemin: Path, bloc: str) -> bool:
    """Insère ou remplace le bloc d'analyse dans une fiche existante.

    Le bloc est placé juste après le titre, avant la première section : c'est ce
    qu'un lecteur veut lire d'abord. Une exécution ultérieure remplace le bloc
    précédent, ce qui rend l'opération idempotente.
    """
    if not chemin.is_file():
        return False
    contenu = chemin.read_text(encoding="utf-8")
    charge = f"{MARQUE_DEBUT}\n{bloc.strip()}\n{MARQUE_FIN}\n"

    if MARQUE_DEBUT in contenu and MARQUE_FIN in contenu:
        avant = contenu[:contenu.index(MARQUE_DEBUT)]
        apres = contenu[contenu.index(MARQUE_FIN) + len(MARQUE_FIN):].lstrip("\n")
        chemin.write_text(avant + charge + "\n" + apres, encoding="utf-8")
        return True

    position = contenu.find("\n## ")
    if position == -1:
        chemin.write_text(contenu.rstrip("\n") + "\n\n" + charge, encoding="utf-8")
    else:
        chemin.write_text(contenu[:position + 1] + charge + contenu[position + 1:],
                          encoding="utf-8")
    return True


def _prose_equipement(role_deduit: dict, intention: dict, redige: dict) -> str:
    """Le texte d'introduction : intention saisie, rédaction assistée, ou déduction."""
    if intention.get("role"):
        return intention["role"]
    if any(redige.values()) if isinstance(redige, dict) else redige:
        morceaux = [redige.get("resume", ""), redige.get("usage", "")]
        if redige.get("reprovisionnement"):
            morceaux.append(f"**Pour le reproduire ailleurs.** "
                            f"{redige['reprovisionnement']}")
        if redige.get("remarques"):
            morceaux.append("**À noter.** " + " ".join(redige["remarques"]))
        return "\n\n".join(m for m in morceaux if m)
    return (f"Rôle **déduit** des données : {role_deduit['resume']} "
            f"(confiance {role_deduit['confiance']}).")


def _enrichir_equipement(racine, modele, eq_id, roles, profondeurs, textes, llm) -> bool:
    fiche = modele.fiches.get(eq_id)
    if not fiche:
        return False
    equipement = modele.equipements[eq_id]
    role_deduit = roles[eq_id]

    bloc = [heading(2, "À quoi sert cet équipement")]
    bloc.append(_prose_equipement(role_deduit, textes["equipements"].get(eq_id) or {},
                                 llm.get(("eq", eq_id)) or {}) + "\n\n")
    bloc.append(definition_list([
        ("Étage", f"{role_deduit['etage']} — {role_deduit['justification']}"),
        ("Fonctions déduites", ", ".join(role_deduit["fonctions"])),
        ("Indices de déduction", " ; ".join(role_deduit["indices"])),
    ]))
    bloc.append(_bloc_sous_modules(modele, eq_id, roles).replace("\n## ", "\n### "))
    bloc.append(_bloc_consommateurs(modele, eq_id, roles).replace("\n## ", "\n### "))
    bloc.append(_bloc_chaine(modele, eq_id, roles, profondeurs).replace("\n## ", "\n### "))
    return _injecter(racine / fiche, "".join(bloc))


def _enrichir_scenario(racine, modele, sc_id, textes, llm) -> bool:
    donnees = modele.scenarios[sc_id]
    scenario = donnees["scenario"]
    fiche = racine / "03-scenarios" / f"{slug(scenario['name'])}.md"
    sortantes = modele.sortantes.get(f"sc:{sc_id}", [])
    declencheurs = [a for a in sortantes if a.relation == "declencheur"]
    lit = [a for a in sortantes if a.relation == "lit" and a.cible.startswith("cmd:")]
    agit = [a for a in sortantes if a.relation == "agit"]
    lance = [a for a in sortantes if a.relation == "lance"]
    appele_par = modele.entrantes.get(f"sc:{sc_id}", [])
    redige = llm.get(("sc", sc_id)) or {}
    intention = textes["scenarios"].get(sc_id) or {}

    bloc = [heading(2, "Ce que fait ce scénario")]
    if intention.get("description"):
        bloc.append(intention["description"] + "\n\n")
    elif any(redige.values()):
        morceaux = [redige.get("resume", ""), redige.get("fonctionnement", ""),
                    redige.get("dependances", "")]
        if redige.get("reprovisionnement"):
            morceaux.append(f"**Pour le reproduire ailleurs.** {redige['reprovisionnement']}")
        if redige.get("remarques"):
            morceaux.append("**À noter.** " + " ".join(redige["remarques"]))
        bloc.append("\n\n".join(m for m in morceaux if m) + "\n\n")
    else:
        bloc.append(f"Nature **déduite** : "
                    f"{_nature_scenario(scenario, declencheurs, lance, appele_par, agit)}.\n\n")

    bloc.append(definition_list([
        ("Lancé par", _lanceurs(modele, scenario, appele_par)),
        ("Commandes lues", len(lit) or "aucune"),
        ("Commandes actionnées", len(agit) or "aucune"),
        ("Scénarios appelés", ", ".join(modele.nom_court(a.cible) for a in lance) or "aucun"),
    ]))
    bloc.append(_bloc_equipements_impliques(modele, lit, agit, declencheurs)
                .replace("\n## ", "\n### "))

    usages = defaultdict(set)
    for arete in sortantes:
        if arete.cible.startswith("var:"):
            usages[arete.cible.split(":", 1)[1]].add(
                "écrit" if arete.relation == "ecrit" else "lit")
    if usages:
        bloc.append(heading(3, "Variables"))
        bloc.append(table(["Variable", "Usage"],
                          [[f"`{nom}`", " et ".join(sorted(actions, reverse=True))]
                           for nom, actions in sorted(usages.items())]))

    dynamiques = [a for a in modele.anomalies
                  if a.element == f"sc:{sc_id}" and a.genre.startswith("reference")]
    if dynamiques:
        bloc.append(heading(3, "Références non résolues"))
        bloc.append("Construites à l'exécution : les équipements concernés "
                    "n'apparaissent pas dans la liste ci-dessus.\n\n")
        bloc.append("".join(f"- {a.detail}\n" for a in dynamiques))
    return _injecter(fiche, "".join(bloc))


def _enrichir_variables(racine, modele, textes, llm) -> bool:
    fiche = racine / "04-variables" / "variables.md"
    if not fiche.is_file():
        return False
    bloc = [heading(2, "Rôle de chaque variable")]
    bloc.append("Qui écrit, qui lit, et à quoi la variable sert.\n")
    for nom in sorted(modele.variables):
        entrantes = modele.entrantes.get(f"var:{nom}", [])
        ecrit = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "ecrit"})
        lu = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "lit"})
        description = ((textes["variables"].get(nom) or {}).get("description")
                       or (llm.get(("var", nom)) or {}).get("description") or "")
        bloc.append(heading(3, f"`{nom}`"))
        if description:
            bloc.append(description + "\n\n")
        bloc.append(f"- Écrite par : {', '.join(ecrit) or '_personne_'}\n")
        bloc.append(f"- Lue par : {', '.join(lu) or '_personne_'}\n")
    return _injecter(fiche, "".join(bloc))


def _ecrire(racine: Path, relatif: str, contenu: str) -> str:
    cible = racine / DIR / relatif
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_text(contenu, encoding="utf-8")
    return relatif


def _charger_intentions(chemin: Path | None, log) -> dict:
    vide = {"equipements": {}, "scenarios": {}, "variables": {}}
    if not chemin:
        return vide
    chemin = Path(chemin)
    if not chemin.is_file():
        log(f"aucun fichier d'intentions à {chemin} — rôles déduits seulement")
        return vide
    donnees = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    resultat = {clef: {str(k): v for k, v in (donnees.get(clef) or {}).items()}
                for clef in vide}
    log(f"intentions reprises de {chemin} : "
        + ", ".join(f"{len(v)} {k}" for k, v in resultat.items() if v))
    return resultat


# --------------------------------------------------------------------------- #
#  Fiche d'équipement
# --------------------------------------------------------------------------- #
def _bloc_sous_modules(modele, eq_id, roles) -> str:
    """Ce dont l'équipement dépend, groupé par équipement source."""
    par_source = defaultdict(list)
    for arete in g.dependances(modele, eq_id):
        if not arete.cible.startswith("cmd:"):
            continue
        cible_id = arete.cible.split(":", 1)[1]
        source_eq = modele.equipement_de(cible_id)
        if not source_eq:
            continue
        ma_commande = modele.commandes.get(arete.source.split(":", 1)[1])
        par_source[str(source_eq["id"])].append((cible_id, arete, ma_commande))

    if not par_source:
        return heading(2, "Sous-modules") + "_Aucune dépendance interne : cet équipement est une source primaire._\n"

    out = [heading(2, f"Sous-modules ({len(par_source)})")]
    out.append("Équipements dont celui-ci dérive ses valeurs.\n\n")
    for source_id, entrees in sorted(par_source.items(),
                                     key=lambda kv: modele.equipements[kv[0]]["name"]):
        source = modele.equipements[source_id]
        materiel = roles[source_id]["materiel"]
        out.append(f"- **{source['name']}** (#{source_id}, {source.get('eqType_name')}"
                   f"{', ' + materiel if materiel else ''})\n")
        # Une même commande source alimente souvent plusieurs commandes locales :
        # on la cite une fois, suivie de tout ce qu'elle alimente.
        groupes = defaultdict(lambda: {"relation": "", "alimente": set()})
        for cible_id, arete, ma_commande in entrees:
            groupe = groupes[cible_id]
            groupe["relation"] = arete.relation
            if ma_commande:
                groupe["alimente"].add(ma_commande["name"])
        for cible_id in sorted(groupes, key=int):
            groupe = groupes[cible_id]
            alimente = (" → alimente " + ", ".join(f"`{n}`" for n in sorted(groupe["alimente"]))
                        if groupe["alimente"] else "")
            out.append(f"    - {modele.reference_cmd(cible_id)}"
                       f"  ·  {RELATIONS.get(groupe['relation'], groupe['relation'])}"
                       f"{alimente}\n")
    return "".join(out)


def _bloc_consommateurs(modele, eq_id, roles) -> str:
    """Qui dépend de cet équipement, et ce qu'il en fait."""
    lignes = defaultdict(list)
    mes_noeuds = {f"eq:{eq_id}"} | {
        f"cmd:{c['id']}" for c in modele.par_equipement.get(eq_id, [])}
    for noeud in mes_noeuds:
        for arete in modele.entrantes.get(noeud, []):
            if arete.source in mes_noeuds:
                continue
            lignes[arete.source].append(arete)

    if not lignes:
        return heading(2, "Utilisé par") + (
            "_Aucun consommateur détecté._ L'équipement n'est référencé ni par un "
            "scénario, ni par un virtuel, ni par une interface. À rapprocher des "
            "références dynamiques signalées dans `points-attention.md` avant d'en "
            "conclure qu'il est inutilisé.\n")

    out = [heading(2, f"Utilisé par ({len(lignes)})")]
    rangs = []
    for source, aretes in sorted(lignes.items(), key=lambda kv: modele.nom_court(kv[0])):
        genre = modele.genre_lisible(source)
        detail = ", ".join(sorted({
            f"{RELATIONS.get(a.relation, a.relation)} "
            f"`{modele.nom_court(a.cible).split(' › ')[-1]}`" for a in aretes}))
        parent = ""
        if source.startswith("cmd:"):
            proprietaire = modele.equipement_de(source.split(":", 1)[1])
            if proprietaire:
                genre = f"{roles[str(proprietaire['id'])]['etage']}"
                parent = f" (#{proprietaire['id']})"
        rangs.append([f"{modele.nom_court(source)}{parent}", genre, detail])
    out.append(table(["Consommateur", "Nature", "Usage"], rangs))
    return "".join(out)


def _bloc_commandes(modele, eq_id) -> str:
    commandes = modele.par_equipement.get(eq_id, [])
    if not commandes:
        return ""
    rangs = []
    for commande in commandes:
        configuration = commande.get("configuration") or {}
        calcul = ""
        for clef in ("calcul", "infoName", "value"):
            valeur = configuration.get(clef)
            if isinstance(valeur, str) and valeur.strip():
                calcul = modele.traduire(valeur)
                break
        rangs.append([
            commande.get("name"), commande.get("type"), commande.get("subType"),
            commande.get("unite") or NA,
            "oui" if str(commande.get("isHistorized")) == "1" else "non",
            f"`{calcul}`" if calcul else NA,
            f"`#{commande['id']}#`",
        ])
    return (heading(2, f"Commandes ({len(commandes)})")
            + table(["Nom", "Type", "Sous-type", "Unité", "Historisé",
                     "Valeur / Calcul", "Réf"], rangs))


def _bloc_chaine(modele, eq_id, roles, profondeurs) -> str:
    montante = _remonter(modele, eq_id, roles)
    descendante = _descendre(modele, eq_id)
    if not (montante or descendante):
        return ""
    out = [heading(2, "Chaîne fonctionnelle")]
    if descendante:
        out.append("En amont (d'où viennent les valeurs) :\n\n")
        out.append("".join(descendante))
    if montante:
        out.append("\nEn aval (à quoi elles servent) :\n\n")
        out.append("".join(montante))
    return "".join(out)


def _descendre(modele, eq_id, profondeur=0, vus=None) -> list:
    """Remonte vers les sources primaires."""
    vus = vus or set()
    if eq_id in vus or profondeur > 5:
        return []
    vus.add(eq_id)
    lignes = []
    sources = sorted({str(modele.equipement_de(a.cible.split(':', 1)[1])["id"])
                      for a in g.dependances(modele, eq_id)
                      if a.cible.startswith("cmd:") and a.relation in ("calcul", "reflet")
                      and modele.equipement_de(a.cible.split(':', 1)[1])})
    for source in sources:
        equipement = modele.equipements[source]
        lignes.append(f"{'    ' * profondeur}- {equipement['name']} "
                      f"(#{source}, {equipement.get('eqType_name')})\n")
        lignes.extend(_descendre(modele, source, profondeur + 1, vus))
    return lignes


def _remonter(modele, eq_id, roles, profondeur=0, vus=None) -> list:
    """Descend vers les consommateurs finaux."""
    vus = vus or set()
    if eq_id in vus or profondeur > 5:
        return []
    vus.add(eq_id)
    lignes = []
    equipements, scenarios = set(), set()
    for source in g.consommateurs(modele, eq_id):
        if source.startswith("cmd:"):
            proprietaire = modele.equipement_de(source.split(":", 1)[1])
            if proprietaire:
                equipements.add(str(proprietaire["id"]))
        elif source.startswith("sc:"):
            scenarios.add(source)
        elif source.startswith(("ecouteur:", "plan:", "vue:")):
            scenarios.add(source)
    for autre in sorted(equipements, key=lambda e: modele.equipements[e]["name"]):
        equipement = modele.equipements[autre]
        lignes.append(f"{'    ' * profondeur}- {equipement['name']} "
                      f"(#{autre}, {roles[autre]['etage']})\n")
        lignes.extend(_remonter(modele, autre, roles, profondeur + 1, vus))
    for noeud in sorted(scenarios, key=modele.nom_court):
        lignes.append(f"{'    ' * profondeur}- **{modele.nom_court(noeud)}** "
                      f"({modele.genre_lisible(noeud)})\n")
    return lignes


# --------------------------------------------------------------------------- #
#  Fiche de scénario
# --------------------------------------------------------------------------- #
def _lanceurs(modele, scenario, appele_par) -> str:
    """Ce qui démarre le scénario, planification interne comprise.

    Un scénario en mode `schedule` est lancé par le cron interne de Jeedom à
    partir de son propre champ de planification : aucune ligne de la table `cron`
    ne le référence, il ne faut donc pas conclure que rien ne le lance.
    """
    sources = [f"{modele.nom_court(a.source)} ({a.contexte})" for a in appele_par]
    if scenario.get("mode") == "schedule" and scenario.get("schedule"):
        sources.insert(0, f"planification interne Jeedom (`{scenario['schedule']}`)")
    if scenario.get("mode") == "provoke" and not sources:
        sources.append("déclencheur ou lancement manuel")
    return ", ".join(sources) or "—"


def _nature_scenario(scenario, declencheurs, lance, appele_par, agit) -> str:
    if scenario.get("mode") == "schedule":
        base = "tâche planifiée"
    elif declencheurs:
        base = "réaction à un changement d'état"
    elif appele_par:
        base = "sous-programme appelé par un autre élément"
    else:
        base = "déclenchement manuel"
    if lance and not agit:
        return f"{base} — orchestrateur, délègue à d'autres scénarios"
    if lance:
        return f"{base} — agit et délègue"
    return base


def _bloc_equipements_impliques(modele, lit, agit, declencheurs) -> str:
    par_equipement = defaultdict(list)
    for arete in declencheurs + lit + agit:
        if not arete.cible.startswith("cmd:"):
            continue
        cmd_id = arete.cible.split(":", 1)[1]
        equipement = modele.equipement_de(cmd_id)
        if equipement:
            par_equipement[str(equipement["id"])].append((cmd_id, arete.relation))
    if not par_equipement:
        return heading(2, "Équipements impliqués") + "_Aucun équipement référencé statiquement._\n"

    out = [heading(2, f"Équipements impliqués ({len(par_equipement)})")]
    for eq_id, entrees in sorted(par_equipement.items(),
                                 key=lambda kv: modele.equipements[kv[0]]["name"]):
        equipement = modele.equipements[eq_id]
        out.append(f"- **{equipement['name']}** (#{eq_id}, {equipement.get('eqType_name')})\n")
        for cmd_id, relation in sorted(set(entrees)):
            out.append(f"    - {modele.reference_cmd(cmd_id)} "
                       f"— {RELATIONS.get(relation, relation)}\n")
    return "".join(out)


def _apercu(valeur, taille: int = 60) -> str:
    texte = str(valeur if valeur is not None else "")
    return texte if len(texte) <= taille else texte[: taille - 1] + "…"


# --------------------------------------------------------------------------- #
#  Pages transverses
# --------------------------------------------------------------------------- #
def _page_chaines(racine, modele, roles, profondeurs) -> str:
    out = [front_matter({"type": "analyse-chaines"})]
    out.append("# Chaînes fonctionnelles\n\n")
    out.append(
        "Du capteur physique à la logique qui l'exploite. Ces chaînes sont ce "
        "qu'il faut reproduire sur une autre solution domotique : le matériel "
        "seul ne porte pas le fonctionnement.\n")

    etages = defaultdict(list)
    for eq_id, information in roles.items():
        etages[information["etage"]].append(eq_id)
    out.append(heading(2, "Les étages"))
    out.append(table(
        ["Étage", "Équipements", "Rôle dans l'architecture"],
        [[nom, len(etages.get(nom, [])), description] for nom, description in (
            ("matériel", "modules radio, source primaire des mesures"),
            ("abstraction", "reflet fonctionnel d'un module, isole la logique du matériel"),
            ("agrégat", "regroupe plusieurs équipements en un indicateur de pièce ou de zone"),
            ("service", "passerelles et services réseau"),
            ("virtuel autonome", "état interne sans source matérielle"),
            ("autre", "non classé"),
        ) if etages.get(nom)]))

    racines = [eq for eq, information in roles.items()
               if information["etage"] == "matériel" and g.consommateurs(modele, eq)]
    out.append(heading(2, f"Chaînes issues du matériel ({len(racines)})"))
    par_piece = defaultdict(list)
    for eq_id in racines:
        par_piece[modele.piece(modele.equipements[eq_id])].append(eq_id)
    for piece, equipements in sorted(par_piece.items()):
        out.append(heading(3, piece))
        for eq_id in sorted(equipements, key=lambda e: modele.equipements[e]["name"]):
            equipement = modele.equipements[eq_id]
            out.append(f"- **{equipement['name']}** (#{eq_id}, "
                       f"{roles[eq_id]['materiel'] or equipement.get('eqType_name')})\n")
            lignes = _remonter(modele, eq_id, roles, profondeur=1)
            out.append("".join(lignes) or "    - _aucun consommateur_\n")
    return _ecrire(racine, "chaines-fonctionnelles.md", "".join(out))


def _page_attention(racine, modele, roles) -> str:
    libelles = {
        "equipement_orphelin": ("Équipements sans consommateur",
            "Aucun scénario, virtuel ou interface ne les référence. À croiser avec "
            "les références dynamiques avant d'en conclure qu'ils sont inutiles."),
        "variable_orpheline": ("Variables jamais citées",
            "Elles existent en base mais aucun scénario ne les lit ni ne les écrit."),
        "variable_inexistante": ("Variables citées mais absentes",
            "Un scénario les manipule alors qu'elles ne figurent pas dans la base : "
            "créées à l'exécution, ou vestige d'un scénario modifié."),
        "reference_dynamique": ("Références construites à l'exécution",
            "Le nom de l'équipement est assemblé dans le code : l'analyse statique "
            "ne peut pas les résoudre, et ne les devine pas."),
        "reference_ambigue": ("Références ambiguës",
            "Plusieurs commandes portent le même couple équipement/commande."),
        "declencheur_non_resolu": ("Déclencheurs non résolus", ""),
        "scenario_inactif": ("Scénarios inactifs",
            "Conservés dans la configuration, ils peuvent encore lire des variables "
            "et fausser la lecture du graphe."),
        "equipement_desactive_utilise": ("Équipements désactivés mais référencés", ""),
    }
    par_genre = defaultdict(list)
    for anomalie in modele.anomalies:
        par_genre[anomalie.genre].append(anomalie)

    out = [front_matter({"type": "analyse-attention", "nombre": len(modele.anomalies)})]
    out.append("# Points d'attention\n\n")
    out.append(table(["Sujet", "Nombre"],
                     [[libelles.get(genre, (genre, ""))[0], len(liste)]
                      for genre, liste in sorted(par_genre.items(),
                                                 key=lambda kv: -len(kv[1]))]))
    for genre, liste in sorted(par_genre.items(), key=lambda kv: -len(kv[1])):
        titre, explication = libelles.get(genre, (genre, ""))
        out.append(heading(2, f"{titre} ({len(liste)})"))
        if explication:
            out.append(f"{explication}\n\n")
        rangs = []
        for anomalie in sorted(liste, key=lambda a: modele.nom_court(a.element)):
            rangs.append([modele.nom_court(anomalie.element),
                          modele.genre_lisible(anomalie.element),
                          anomalie.detail])
        out.append(table(["Élément", "Nature", "Détail"], rangs))
    return _ecrire(racine, "points-attention.md", "".join(out))


def _export_graphe(racine, modele, roles) -> str:
    noeuds = []
    for eq_id, equipement in modele.equipements.items():
        noeuds.append({"id": f"eq:{eq_id}", "genre": "equipement",
                       "nom": equipement["name"], "piece": modele.piece(equipement),
                       "plugin": equipement.get("eqType_name"),
                       "etage": roles[eq_id]["etage"],
                       "fonctions": roles[eq_id]["fonctions"],
                       "materiel": roles[eq_id]["materiel"]})
    for cmd_id, commande in modele.commandes.items():
        equipement = modele.equipement_de(cmd_id)
        noeuds.append({"id": f"cmd:{cmd_id}", "genre": "commande",
                       "nom": commande["name"],
                       "equipement": equipement["name"] if equipement else None,
                       "equipement_id": f"eq:{commande['eqLogic_id']}",
                       "type": commande.get("type"), "sous_type": commande.get("subType"),
                       "unite": commande.get("unite"),
                       "generic_type": commande.get("generic_type")})
    for sc_id, donnees in modele.scenarios.items():
        scenario = donnees["scenario"]
        noeuds.append({"id": f"sc:{sc_id}", "genre": "scenario", "nom": scenario["name"],
                       "mode": scenario.get("mode"), "groupe": scenario.get("group"),
                       "actif": bool(int(scenario.get("isActive") or 0))})
    for nom, valeur in modele.variables.items():
        noeuds.append({"id": f"var:{nom}", "genre": "variable", "nom": nom,
                       "valeur": _apercu(valeur, 120)})
    aretes = [{"source": a.source, "source_nom": modele.nom_court(a.source),
               "cible": a.cible, "cible_nom": modele.nom_court(a.cible),
               "relation": a.relation, "contexte": a.contexte,
               "expression": a.expression or None} for a in modele.aretes]
    contenu = json.dumps({
        "genere_le": datetime.now().isoformat(timespec="seconds"),
        "export": str(racine.name),
        "noeuds": noeuds, "aretes": aretes,
        "relations": RELATIONS,
    }, indent=2, ensure_ascii=False)
    return _ecrire(racine, "graphe.json", contenu)


def _export_csv(racine, modele) -> str:
    tampon = io.StringIO()
    plume = csv.writer(tampon, delimiter=";", lineterminator="\n")
    plume.writerow(["source_genre", "source_id", "source_nom", "relation",
                    "cible_genre", "cible_id", "cible_nom", "contexte"])
    for arete in modele.aretes:
        plume.writerow([
            arete.source.split(":")[0], arete.source.split(":", 1)[1],
            modele.nom_court(arete.source),
            RELATIONS.get(arete.relation, arete.relation),
            arete.cible.split(":")[0], arete.cible.split(":", 1)[1],
            modele.nom_court(arete.cible), arete.contexte,
        ])
    return _ecrire(racine, "dependances.csv", tampon.getvalue())


def _gabarit_intentions(racine, modele, roles) -> str:
    lignes = [
        "# Intentions — le « pourquoi » que l'analyse ne peut pas déduire.",
        "# Copier ce fichier à la racine du projet sous le nom `intentions.yaml`,",
        "# puis renseigner librement. Les textes remontent dans les fiches d'analyse,",
        "# sous la rubrique « Rôle fonctionnel » ou « Description fonctionnelle ».",
        "",
        "equipements:",
    ]
    for eq_id in sorted(modele.equipements, key=lambda e: int(e)):
        equipement = modele.equipements[eq_id]
        lignes.append(f"  # {equipement['name']} — {modele.piece(equipement)} — "
                      f"{roles[eq_id]['etage']} — déduit : {roles[eq_id]['resume'][:70]}")
        lignes.append(f"  {eq_id}:")
        lignes.append('    role: ""')
    lignes.append("")
    lignes.append("scenarios:")
    for sc_id in sorted(modele.scenarios, key=lambda s: int(s)):
        scenario = modele.scenarios[sc_id]["scenario"]
        lignes.append(f"  # {scenario['name']} — {scenario.get('group') or 'sans groupe'} "
                      f"— {scenario.get('mode')}")
        lignes.append(f"  {sc_id}:")
        lignes.append('    description: ""')
    lignes.append("")
    lignes.append("variables:")
    for nom in sorted(modele.variables):
        lignes.append(f"  {nom}:")
        lignes.append('    description: ""')
    return _ecrire(racine, "intentions.example.yaml", "\n".join(lignes) + "\n")


def _page_index(racine, modele, roles, profondeurs, textes) -> str:
    etages = defaultdict(int)
    for information in roles.values():
        etages[information["etage"]] += 1
    relations = defaultdict(int)
    for arete in modele.aretes:
        relations[arete.relation] += 1

    out = [front_matter({"type": "analyse-index"})]
    out.append("# Analyse croisée\n\n")
    out.append(
        "Ce que l'export statique ne dit pas : à quoi sert chaque élément, qui en "
        "dépend, et ce qui casse si on le retire. Tout est reconstitué depuis les "
        "données brutes de cet export, sans accès au serveur.\n")

    out.append(heading(2, "Ce qui a été relié"))
    out.append(table(["Relation", "Nombre", "Signification"],
        [[RELATIONS.get(nom, nom), relations[nom], description]
         for nom, description in (
            ("calcul", "une commande virtuelle est calculée depuis une autre"),
            ("reflet", "une commande recopie la valeur d'une autre"),
            ("lit", "un scénario lit une commande d'information"),
            ("agit", "un scénario actionne une commande"),
            ("declencheur", "un changement de valeur démarre un scénario"),
            ("ecrit", "un scénario écrit une variable globale"),
            ("lance", "un élément démarre un scénario"),
            ("surveille", "un plugin écoute une commande"),
            ("affiche", "une interface présente un élément"),
            ("configuration", "une configuration référence une commande"),
        ) if relations.get(nom)]))

    out.append(heading(2, "Architecture en étages"))
    out.append(
        "La hiérarchie des équipements virtuels est le cœur du modèle "
        "fonctionnel : elle isole la logique du matériel, et c'est elle qu'il faut "
        "reproduire ailleurs.\n\n")
    out.append(table(["Étage", "Équipements"],
                     [[nom, nombre] for nom, nombre in sorted(etages.items(),
                                                              key=lambda kv: -kv[1])]))
    profondeur_max = max(profondeurs.values()) if profondeurs else 0
    out.append(f"\nProfondeur maximale de dérivation : **{profondeur_max}** niveaux.\n")

    out.append(heading(2, "Où regarder"))
    out.append(table(["Fichier", "Contenu"], [
        ["`equipements/<pièce>/<équipement>.md`",
         "rôle, sous-modules, consommateurs, commandes, chaîne fonctionnelle"],
        ["`scenarios/<scénario>.md`",
         "déclencheurs, équipements impliqués, variables, scénarios liés"],
        ["`variables.md`", "qui écrit et qui lit chaque variable"],
        ["`chaines-fonctionnelles.md`", "du capteur physique à la logique"],
        ["`points-attention.md`", f"{len(modele.anomalies)} constats à examiner"],
        ["`graphe.json`", "graphe complet, identifiants et noms"],
        ["`dependances.csv`", "les mêmes dépendances à plat"],
        ["`intentions.example.yaml`", "gabarit à remplir pour le « pourquoi »"],
    ]))

    renseignes = sum(len(v) for v in textes.values())
    out.append(heading(2, "Limites assumées"))
    out.append(
        f"- Les rôles sont **déduits**, jamais déclarés : Jeedom ne porte "
        f"`generic_type` que sur {sum(1 for c in modele.commandes.values() if c.get('generic_type'))} "
        f"commandes sur {len(modele.commandes)}. Chaque fiche affiche les indices "
        f"ayant produit sa déduction et un niveau de confiance.\n"
        f"- Les références construites à l'exécution ne sont pas résolues, et sont "
        f"signalées comme telles plutôt que devinées.\n"
        f"- L'intention — pourquoi tel choix a été fait — n'est pas déductible : "
        f"{renseignes} texte(s) repris du fichier d'intentions à ce jour.\n"
        f"- Le code des scénarios n'est pas reproduit ; l'export statique le "
        f"contient déjà, commenté.\n")
    return _ecrire(racine, "README.md", "".join(out))
