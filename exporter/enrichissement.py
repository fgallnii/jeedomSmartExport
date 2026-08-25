"""Rédaction assistée : ce que le graphe établit, un modèle le met en mots.

Deux passes, comme le ferait un humain découvrant l'installation :

1. **passe globale** — un seul appel voit l'inventaire complet, les chaînes et les
   anomalies, et produit une compréhension d'ensemble : zones, sous-systèmes,
   conventions de nommage, dépendances critiques. Elle est écrite dans l'export et
   sert de contexte à la suite ;
2. **passe par élément** — pour chaque équipement, scénario et variable, un appel
   reçoit cette compréhension globale (identique à chaque fois, donc mise en cache
   côté API) et le dossier de faits de l'élément.

Le modèle ne reçoit que des faits établis par l'analyse statique. Il n'invente pas
de dépendances : il explique celles qui lui sont fournies, et signale ce qui lui
paraît incohérent.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

from . import graphe as g
from .llm import Redacteur

# Expurgation avant envoi : le code des scénarios et les valeurs de variables
# contiennent parfois des identifiants en dur. Un modèle n'a pas besoin de la
# valeur d'un jeton pour décrire la fonction qu'il sert.
MOTIFS_A_EXPURGER = (
    # valeurs chiffrées par Jeedom
    (re.compile(r"crypt:[A-Za-z0-9+/=]{8,}"), "crypt:<expurgé>"),
    # chaînes purement hexadécimales : clés, empreintes, jetons
    (re.compile(r"\b[0-9a-fA-F]{24,}\b"), "<jeton expurgé>"),
    # blocs base64 : identifiants d'API, en-têtes d'authentification
    (re.compile(r"\b(?=[A-Za-z0-9+/]*[a-z])(?=[A-Za-z0-9+/]*[A-Z])"
                r"(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]{24,}={0,2}\b"), "<jeton expurgé>"),
    # numéros de téléphone français
    (re.compile(r"\b0[1-9](?:[ .-]?\d{2}){4}\b"), "<numéro expurgé>"),
)


def expurger(texte: str, redacteur_confidentialite=None) -> str:
    """Retire les identifiants d'un dossier de faits avant de le transmettre."""
    if not texte:
        return texte
    for motif, remplacement in MOTIFS_A_EXPURGER:
        texte = motif.sub(remplacement, texte)
    if redacteur_confidentialite is not None:
        texte = redacteur_confidentialite.text(texte)
    return texte


CONSIGNE = """Tu documentes une installation domotique Jeedom pour deux lecteurs :
un humain qui doit la comprendre et la maintenir, et une équipe qui devra la
reconstruire sur une autre solution domotique.

Règles de rédaction :
- écris en français, au présent, sans jargon inutile ;
- n'affirme que ce que les faits fournis établissent ; ne devine pas de
  dépendances, ne complète pas par des suppositions sur du matériel ;
- explique la finalité, pas la mécanique déjà visible dans les données : dire
  « alimente l'agrégat de pièce ENTREE » est utile, recopier la formule ne l'est
  pas ;
- pour un scénario, décris ce qu'il accomplit fonctionnellement et dans quel ordre,
  sans reproduire le code ;
- si un élément paraît inutilisé, redondant ou incohérent, dis-le sobrement ;
- pas de titres, pas de listes à puces, pas de gras : du texte suivi, court ;
- chaque champ est un texte suivi complet : jamais une phrase d'annonce suivie d'un
  deux-points, puisque la liste annoncée ne peut pas être écrite. Au lieu de « il
  dépend des commandes suivantes : », écrire « il dépend de l'heure de lever du
  soleil et de la variable IS_NIGHT » ;
- les champs sont lus à la suite : ne redis pas dans l'un ce qu'un autre a déjà dit.
  Chacun apporte quelque chose que les précédents n'ont pas donné ;
- nomme les scénarios, équipements et variables concernés au lieu d'écrire « plusieurs
  scénarios » ou « certaines commandes » ;
- une liste de faits peut être annoncée comme partielle : ne juge jamais ce qui n'y
  figure pas. Une commande non listée n'est pas une commande inutilisée."""

SCHEMA_EQUIPEMENT = {
    "type": "object",
    "properties": {
        "resume": {"type": "string",
                   "description": "Une phrase : à quoi sert cet équipement. Pas "
                                  "d'identifiant numérique dans le texte."},
        "usage": {"type": "string",
                  "description": "Deux à quatre phrases : où et par quoi il est "
                                 "utilisé, ce qui dépend de lui, ce que sa perte "
                                 "casserait. Cite nommément les scénarios et "
                                 "équipements de la rubrique « Utilisé par » — écrire "
                                 "« plusieurs scénarios » ou « d'autres équipements » "
                                 "est une réponse fausse, puisque leurs noms sont "
                                 "donnés."},
        "reprovisionnement": {"type": "string",
                              "description": "Une à deux phrases : ce qu'il faut "
                                             "savoir pour reproduire sa fonction "
                                             "sur une autre solution."},
        "remarques": {"type": "array", "items": {"type": "string"},
                      "description": "Zéro à trois observations, chacune une phrase "
                                     "autonome : incohérence, redondance, élément "
                                     "inutilisé. Ne reprends pas cette consigne dans la "
                                     "réponse. Tableau vide s'il n'y a rien à dire."},
    },
    "required": ["resume", "usage", "reprovisionnement", "remarques"],
    "additionalProperties": False,
}

SCHEMA_SCENARIO = {
    "type": "object",
    "properties": {
        "resume": {"type": "string", "description": "Une phrase : ce que fait ce scénario."},
        "fonctionnement": {"type": "string",
                           "description": "Trois à six phrases de texte suivi, sans "
                                          "liste ni numérotation ni retour à la ligne. "
                                          "Le code est déjà exporté à côté de cette "
                                          "fiche : n'en fais pas le récit étape par "
                                          "étape. Explique à quoi sert la logique — "
                                          "quelle décision est prise, sur quelles "
                                          "conditions, et ce que le reste de "
                                          "l'installation en fait."},
        "dependances": {"type": "string",
                        "description": "Deux à trois phrases de texte suivi, sans liste "
                                       "ni retour à la ligne : ce dont il dépend et ce "
                                       "qui dépend de lui, en nommant les éléments dans "
                                       "la phrase même."},
        "reprovisionnement": {"type": "string",
                              "description": "Une à deux phrases : ce qu'il faudrait "
                                             "refaire ailleurs pour obtenir la même "
                                             "fonction. Dis ce qu'il faut construire, "
                                             "pas ce que ce scénario ne fait pas."},
        "remarques": {"type": "array", "items": {"type": "string"},
                      "description": "Zéro à trois observations, chacune une phrase "
                                     "autonome affirmant un fait établi par les faits "
                                     "fournis. Ne reprends pas cette consigne dans la "
                                     "réponse, et ne conclus pas de l'absence d'une "
                                     "information qu'un élément est inutilisé : la "
                                     "portée réelle des variables écrites est donnée "
                                     "plus haut. Tableau vide s'il n'y a rien à dire."},
    },
    "required": ["resume", "fonctionnement", "dependances", "reprovisionnement",
                 "remarques"],
    "additionalProperties": False,
}

SCHEMA_VARIABLES = {
    "type": "object",
    "properties": {
        "variables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nom": {"type": "string"},
                    "description": {"type": "string",
                                    "description": "Deux à trois phrases : ce que "
                                                   "contient la variable, qui l'écrit, "
                                                   "qui la lit, et à quoi ça sert."},
                },
                "required": ["nom", "description"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["variables"],
    "additionalProperties": False,
}


# --------------------------------------------------------------------------- #
#  Dossiers de faits
# --------------------------------------------------------------------------- #
def digest(modele, roles, profondeurs) -> str:
    """Inventaire complet de l'installation — préfixe stable, mis en cache.

    Aucune donnée volatile ici : ni horodatage, ni valeur de capteur, sans quoi
    le cache côté API serait invalidé à chaque exécution.
    """
    lignes = ["INVENTAIRE DE L'INSTALLATION", ""]

    lignes.append("PIÈCES")
    for oid, objet in sorted(modele.objets.items(), key=lambda kv: kv[1].get("chemin") or ""):
        nombre = sum(1 for e in modele.equipements.values()
                     if str(e.get("object_id")) == oid)
        lignes.append(f"  {objet.get('chemin')} — {nombre} équipement(s)")

    lignes.append("")
    lignes.append("ÉQUIPEMENTS (nom, id, pièce, plugin, étage, rôle déduit)")
    for eq_id, equipement in sorted(modele.equipements.items(),
                                    key=lambda kv: kv[1]["name"]):
        information = roles[eq_id]
        lignes.append(
            f"  {equipement['name']} #{eq_id} | {modele.piece(equipement)} | "
            f"{equipement.get('eqType_name')} | {information['etage']} | "
            f"{information['resume']}")

    lignes.append("")
    lignes.append("SCÉNARIOS (nom, id, groupe, mode, déclencheurs)")
    for sc_id, donnees in sorted(modele.scenarios.items(),
                                 key=lambda kv: kv[1]["scenario"]["name"]):
        scenario = donnees["scenario"]
        declencheurs = sum(1 for a in modele.sortantes.get(f"sc:{sc_id}", [])
                           if a.relation == "declencheur")
        actif = "actif" if int(scenario.get("isActive") or 0) else "inactif"
        lignes.append(f"  {scenario['name']} #{sc_id} | {scenario.get('group')} | "
                      f"{scenario.get('mode')} | {declencheurs} déclencheur(s) | {actif}")

    lignes.append("")
    lignes.append("VARIABLES (nom, scénarios qui écrivent, scénarios qui lisent)")
    for nom in sorted(modele.variables):
        entrantes = modele.entrantes.get(f"var:{nom}", [])
        ecrit = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "ecrit"})
        lu = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "lit"})
        lignes.append(f"  {nom} | écrit: {', '.join(ecrit) or 'personne'} | "
                      f"lu: {', '.join(lu) or 'personne'}")

    lignes.append("")
    lignes.append("ARCHITECTURE EN ÉTAGES")
    compte = defaultdict(int)
    for information in roles.values():
        compte[information["etage"]] += 1
    for etage, nombre in sorted(compte.items(), key=lambda kv: -kv[1]):
        lignes.append(f"  {etage} : {nombre}")
    lignes.append(f"  profondeur maximale de dérivation : {max(profondeurs.values() or [0])}")

    lignes.append("")
    lignes.append("POINTS D'ATTENTION RELEVÉS AUTOMATIQUEMENT")
    par_genre = defaultdict(list)
    for anomalie in modele.anomalies:
        par_genre[anomalie.genre].append(modele.nom_court(anomalie.element))
    for genre, elements in sorted(par_genre.items()):
        lignes.append(f"  {genre} ({len(elements)}) : {', '.join(sorted(elements)[:12])}")
    return "\n".join(lignes)


COMMANDES_PAR_PAQUET = 25


def paquet_equipement(modele, eq_id, roles) -> str:
    equipement = modele.equipements[eq_id]
    information = roles[eq_id]
    lignes = [
        f"ÉQUIPEMENT « {equipement['name']} » #{eq_id}",
        f"Pièce : {modele.chemin_piece(equipement)}",
        f"Plugin : {equipement.get('eqType_name')} | Étage : {information['etage']} "
        f"({information['justification']})",
        f"Matériel : {information['materiel'] or 'aucun (équipement logiciel)'}",
        f"Rôle déduit automatiquement : {information['resume']} "
        f"(confiance {information['confiance']})",
        f"Actif : {'oui' if int(equipement.get('isEnable') or 0) else 'non'}",
    ]
    dependances = [a for a in g.dependances(modele, eq_id)
                   if a.cible.startswith("cmd:")]
    if dependances:
        lignes.append("Dépend de :")
        vues = {}
        for arete in dependances:
            source = modele.equipement_de(arete.cible.split(":", 1)[1])
            identite = (f" (équipement #{source['id']}, {source.get('eqType_name')})"
                        if source else "")
            vues[f"  {modele.nom_court(arete.cible)}{identite} — {arete.relation}"] = None
        lignes.extend(vues)

    mes_noeuds = {f"eq:{eq_id}"} | {
        f"cmd:{c['id']}" for c in modele.par_equipement.get(eq_id, [])}
    usages = defaultdict(set)
    for noeud in mes_noeuds:
        for arete in modele.entrantes.get(noeud, []):
            if arete.source not in mes_noeuds:
                usages[arete.source].add(
                    f"{arete.relation} {modele.nom_court(arete.cible).split(' › ')[-1]}")
    if usages:
        lignes.append("Utilisé par :")
        for noeud in sorted(usages, key=lambda n: (modele.nom_court(n), n)):
            lignes.append(f"  {modele.nom_court(noeud)} "
                          f"({modele.genre_lisible(noeud)}) — "
                          f"{', '.join(sorted(usages[noeud]))}")
    else:
        lignes.append("Utilisé par : aucun consommateur détecté statiquement.")

    finalites = _finalites(modele, eq_id)
    if finalites:
        lignes.append(f"Finalités atteintes en remontant la chaîne : "
                      f"{', '.join(finalites)}")

    # La liste des commandes vient en dernier, et plafonnée. Un équipement météo en
    # compte 119 : les énumérer avant l'usage noie les cinq lignes qui disent à quoi
    # il sert, et un petit modèle écrit alors « plusieurs scénarios » au lieu de les
    # nommer. Le détail exhaustif figure déjà dans la fiche exportée, à côté de ce
    # texte : le modèle n'en a pas besoin pour décrire une finalité.
    commandes = modele.par_equipement.get(eq_id, [])
    retenues = sorted(commandes,
                      key=lambda c: (c.get("type") != "action",
                                     not c.get("generic_type"),
                                     c.get("name") or ""))[:COMMANDES_PAR_PAQUET]
    lignes.append(f"Commandes ({len(commandes)}"
                  + (f", les {len(retenues)} plus significatives"
                     if len(commandes) > len(retenues) else "") + ") :")
    for commande in retenues:
        configuration = commande.get("configuration") or {}
        calcul = next((modele.traduire(configuration[c])
                       for c in ("calcul", "infoName", "value")
                       if isinstance(configuration.get(c), str) and configuration[c].strip()), "")
        lignes.append(
            f"  {commande['name']} ({commande.get('type')}/{commande.get('subType')}"
            f"{', ' + commande['unite'] if commande.get('unite') else ''}"
            f"{', ' + commande['generic_type'] if commande.get('generic_type') else ''})"
            + (f" = {calcul}" if calcul else ""))
    if len(commandes) > len(retenues):
        lignes.append(f"  … et {len(commandes) - len(retenues)} autres commandes non "
                      f"listées ici, détaillées dans la fiche elle-même.")
    return "\n".join(lignes)


def _finalites(modele, eq_id: str) -> list:
    """Consommateurs terminaux atteints de proche en proche.

    On traverse les équipements qui dérivent les uns des autres, et on retient ce
    qui n'est pas un équipement : scénarios, écouteurs, interfaces. C'est la
    réponse à « à qui cet équipement sert-il, au bout du compte ».
    """
    vus, a_traiter, finalites = {eq_id}, [eq_id], {}
    while a_traiter:
        courant = a_traiter.pop()
        for noeud in g.consommateurs(modele, courant):
            if noeud.startswith("cmd:"):
                proprietaire = modele.equipement_de(noeud.split(":", 1)[1])
                suivant = str(proprietaire["id"]) if proprietaire else None
            elif noeud.startswith("eq:"):
                suivant = noeud.split(":", 1)[1]
            else:
                finalites[f"{modele.nom_court(noeud)} "
                          f"({modele.genre_lisible(noeud)})"] = None
                continue
            if suivant and suivant not in vus:
                vus.add(suivant)
                a_traiter.append(suivant)
    return sorted(finalites)


def paquet_scenario(modele, sc_id) -> str:
    donnees = modele.scenarios[sc_id]
    scenario = donnees["scenario"]
    sortantes = modele.sortantes.get(f"sc:{sc_id}", [])

    def cibles(relation, prefixe="cmd:"):
        return sorted({modele.nom_court(a.cible) for a in sortantes
                       if a.relation == relation and a.cible.startswith(prefixe)})

    lignes = [
        f"SCÉNARIO « {scenario['name']} » #{sc_id}",
        f"Groupe : {scenario.get('group')} | Mode : {scenario.get('mode')} | "
        f"{'actif' if int(scenario.get('isActive') or 0) else 'inactif'}",
        f"Planification : {scenario.get('schedule') or 'aucune'}",
        f"Description saisie dans Jeedom : {scenario.get('description') or 'aucune'}",
        f"Déclenché par : {', '.join(cibles('declencheur')) or 'aucun déclencheur'}",
        f"Commandes lues : {', '.join(cibles('lit')) or 'aucune'}",
        f"Commandes actionnées : {', '.join(cibles('agit')) or 'aucune'}",
        f"Variables écrites : {', '.join(cibles('ecrit', 'var:')) or 'aucune'}",
        f"Variables lues : {', '.join(cibles('lit', 'var:')) or 'aucune'}",
        f"Scénarios appelés : {', '.join(cibles('lance', 'sc:')) or 'aucun'}",
        f"Appelé par : {', '.join(modele.nom_court(a.source) for a in modele.entrantes.get(f'sc:{sc_id}', [])) or 'personne'}",
    ]

    # Sans cette portée, un modèle conclut de l'absence d'information que les
    # variables écrites ne servent à personne. Le graphe sait qui les lit : le lui
    # dire évite une affirmation fausse, et c'est justement ce qui fait la valeur de
    # la fiche — à quoi sert ce que ce scénario produit.
    for variable in cibles("ecrit", "var:"):
        autres = sorted({modele.nom_court(a.source)
                         for a in modele.entrantes.get(f"var:{variable}", [])
                         if a.source != f"sc:{sc_id}"})
        lignes.append(f"Variable écrite « {variable} » également utilisée par : "
                      f"{', '.join(autres) if autres else 'personne d\'autre'}")

    code = _extraire_code(donnees)
    if code:
        lignes.append("")
        lignes.append("CONTENU DU SCÉNARIO (à expliquer, pas à recopier) :")
        lignes.append(code[:6000])
    return "\n".join(lignes)


def _extraire_code(donnees) -> str:
    """Expressions et code des éléments du scénario, à plat."""
    charge = (donnees.get("export") or {}).get("export") or {}
    morceaux = []

    def parcourir(element, profondeur=0):
        if not isinstance(element, dict):
            return
        marge = "  " * profondeur
        for sous in element.get("subElements") or []:
            if not isinstance(sous, dict):
                continue
            morceaux.append(f"{marge}[{sous.get('type')}/{sous.get('subtype')}]")
            for expression in sous.get("expressions") or []:
                if not isinstance(expression, dict):
                    continue
                if isinstance(expression.get("element"), dict):
                    parcourir(expression["element"], profondeur + 1)
                    continue
                texte = str(expression.get("expression") or "").strip()
                options = expression.get("options") or {}
                detail = ", ".join(f"{k}={v}" for k, v in options.items()
                                   if v not in ("", None))
                if texte or detail:
                    morceaux.append(f"{marge}  {expression.get('type')}: {texte}"
                                    + (f" ({detail})" if detail else ""))

    for element in charge.get("elements") or []:
        morceaux.append(f"[{element.get('type')}]")
        parcourir(element, 1)
    return "\n".join(morceaux)


# Un modèle lent plafonne sur sa longueur de sortie avant d'avoir fini la liste :
# vingt variables en un appel, et les douze dernières manquent sans que rien ne le
# signale. On découpe donc en paquets dont la réponse tient dans le budget.
VARIABLES_PAR_APPEL = 6
# Une valeur de variable peut peser plusieurs kilo-octets : un dossier de volets
# roulants observé ici fait 4 270 caractères pour trente entrées. La couper au
# rang 160 laissait le modèle décrire une variable sur les 4 % qu'il en voyait,
# et le poussait à conclure qu'elle était vide ou inutilisée, travers connu du
# petit modèle. On resume donc la structure plutot que d'en couper le debut.
BUDGET_VALEUR_VARIABLE = 700
# Six cents mots demandés font environ mille jetons ; le double laisse de la marge
# sans qu'un tirage bavard coûte dix minutes de génération.
BUDGET_GLOBALE = 2500


def lots_variables(modele) -> list[list[str]]:
    noms = sorted(modele.variables)
    return [noms[i:i + VARIABLES_PAR_APPEL]
            for i in range(0, len(noms), VARIABLES_PAR_APPEL)]


def resumer_valeur(valeur: str, budget: int = BUDGET_VALEUR_VARIABLE) -> str:
    """Valeur de variable telle qu'elle est presentee au modele.

    En dessous du budget, la valeur passe entiere. Au-dessus, une coupe brute
    tromperait le lecteur : elle donne le debut d'une liste sans dire qu'il y en
    a trente, et rien ne signale que le reste manque. On decrit alors la
    structure, ce qui informe mieux qu'un extrait et coute moins de jetons.

    Tout ce qui sort d'ici est trie : ces lignes entrent dans un dossier de faits
    qui sert de cle de cache, et un `set` parcouru tel quel changerait le texte
    d'un processus a l'autre (invariant 1).
    """
    valeur = str(valeur or "")
    if len(valeur) <= budget:
        return valeur or "(vide)"

    try:
        charge = json.loads(valeur)
    except (json.JSONDecodeError, ValueError):
        return (f"{valeur[:budget]} [...] "
                f"(tronquee : {len(valeur)} caracteres au total)")

    if isinstance(charge, list) and charge and all(isinstance(e, dict) for e in charge):
        cles = sorted({c for entree in charge for c in entree})
        lignes = [f"liste JSON de {len(charge)} entrees, champs : {', '.join(cles)}"]
        for cle in cles:
            vues = sorted({str(entree[cle]) for entree in charge if cle in entree
                           and not isinstance(entree[cle], (dict, list))})
            if not vues:
                continue
            if len(vues) <= 8:
                lignes.append(f"  {cle} : {', '.join(vues)}")
            else:
                lignes.append(f"  {cle} : {len(vues)} valeurs distinctes, "
                              f"de {vues[0]} a {vues[-1]}")
        lignes.append("  premiere entree : "
                      + json.dumps(charge[0], ensure_ascii=False, sort_keys=True))
        lignes.append(f"  ({len(valeur)} caracteres au total, valeur complete dans "
                      f"04-variables/variables.json)")
        return "\n".join(lignes)

    if isinstance(charge, list):
        vues = sorted({str(e) for e in charge})
        apercu = ', '.join(vues[:12]) + (" [...]" if len(vues) > 12 else "")
        return (f"liste JSON de {len(charge)} elements, "
                f"{len(vues)} distincts : {apercu} "
                f"({len(valeur)} caracteres au total)")

    if isinstance(charge, dict):
        return (f"objet JSON, champs : {', '.join(sorted(charge))} "
                f"({len(valeur)} caracteres au total, valeur complete dans "
                f"04-variables/variables.json)")

    return f"{valeur[:budget]} [...] (tronquee : {len(valeur)} caracteres au total)"


def paquet_variables(modele, noms=None) -> str:
    lignes = ["VARIABLES GLOBALES DE L'INSTALLATION", ""]
    for nom in (noms if noms is not None else sorted(modele.variables)):
        entrantes = modele.entrantes.get(f"var:{nom}", [])
        ecrit = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "ecrit"})
        lu = sorted({modele.nom_court(a.source) for a in entrantes if a.relation == "lit"})
        valeur = resumer_valeur(modele.variables.get(nom))
        lignes.append(f"{nom}")
        lignes.append(f"  écrite par : {', '.join(ecrit) or 'personne'}")
        lignes.append(f"  lue par    : {', '.join(lu) or 'personne'}")
        lignes.append(f"  valeur observée : {valeur}")
    return "\n".join(lignes)


# --------------------------------------------------------------------------- #
#  Dédoublonnage des phrases
# --------------------------------------------------------------------------- #
# Les champs d'une fiche sont lus à la suite, mais le modèle les rédige
# séparément : il lui arrive de replacer la même phrase dans trois d'entre eux.
# La consigne le lui interdit sans y parvenir toujours — d'autant moins que le
# modèle est petit. On le corrige ici, après coup : c'est déterministe, ça
# n'invente rien, et ça vaut pour n'importe quel modèle.
ORDRE_CHAMPS = ("resume", "usage", "fonctionnement", "dependances",
                "reprovisionnement", "remarques")
SEUIL_REDONDANCE = 0.85


def _empreinte_phrase(phrase: str) -> str:
    nu = unicodedata.normalize("NFKD", phrase.lower())
    nu = "".join(c for c in nu if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", nu).split())


def _phrases(texte: str) -> list[str]:
    """Découpe en phrases, en gardant la ponctuation finale."""
    return [m.group(0).strip() for m in re.finditer(r"[^.!?]+[.!?]*", texte) if m.group(0).strip()]


ELISION = re.compile(r"\b([Ll])e (?=[aàâeéèêiîoôuû])")
# Phrase qui annonce une liste que le champ ne peut pas contenir : « Voici les
# détails clés : », « Il dépend des variables suivantes : ». Le modèle s'arrête là.
# Vu trois fois sur qwen2.5:7b malgré la consigne ; la couper est sans risque, elle
# ne porte aucune information.
ANNONCE = re.compile(r"(?:^|(?<=[.!?]))\s*[^.!?]{0,160}:\s*$")


def _couper_annonce(texte: str) -> str:
    """Retire une phrase d'annonce laissée sans suite."""
    return ANNONCE.sub("", texte).strip()


def _corriger_elision(texte: str) -> str:
    """« Le équipement » → « L'équipement ».

    Faute franche que les petits modèles répètent. La règle est bornée aux voyelles :
    « le hall » et « le yaourt », corrects, ne sont pas touchés.
    """
    return ELISION.sub(lambda m: f"{m.group(1)}'", texte)


def plausible(resultat: dict, champ_pivot: str = "resume") -> bool:
    """Le champ pivot ressemble-t-il à une phrase, ou à une case remplie ?

    Un petit modèle décroche parfois : au lieu de rédiger, il recopie une valeur du
    paquet de faits dans chaque champ — « Meteo Exterieure », « pilotable (confiance
    faible) ». La sortie est conforme au schéma et inutilisable. Constaté sur le
    paquet le plus volumineux du parc, celui d'un équipement à 119 commandes.

    Mieux vaut alors renoncer à la fiche : le rôle déduit automatiquement, lui, est
    toujours exact. Une documentation absente se voit ; une documentation vide de sens
    se lit comme si elle disait quelque chose.
    """
    texte = (resultat or {}).get(champ_pivot) or ""
    if not isinstance(texte, str):
        return False
    return len(texte.split()) >= 8 and texte.rstrip().endswith((".", "!", "?"))


def dedoublonner(resultat: dict) -> dict:
    """Retire d'un champ toute phrase déjà dite par un champ précédent.

    Un champ n'est jamais vidé de sa première phrase : mieux vaut une redite
    isolée qu'une rubrique vide. Un champ intégralement redondant, lui, disparaît
    — le gabarit des fiches sait ne pas afficher une valeur absente.
    """
    if not isinstance(resultat, dict):
        return resultat
    vues: list[str] = []

    def garder(phrase: str, premiere: bool) -> bool:
        empreinte = _empreinte_phrase(phrase)
        if len(empreinte) < 12:          # fragment : rien à juger
            return True
        # Sur une phrase courte, un seul mot de différence porte l'information —
        # « utilisé par CRON Réveils » et « utilisé par CRON Veilles » se ressemblent
        # à plus de 90 %. On n'y retire donc que les répétitions à l'identique ; la
        # comparaison approchée est réservée aux phrases assez longues pour qu'un
        # écart de 15 % soit du style et non du sens.
        seuil = SEUIL_REDONDANCE if len(empreinte) >= 40 else 1.0
        proche = any(SequenceMatcher(None, empreinte, vue).ratio() >= seuil
                     for vue in vues)
        if proche and not premiere:
            return False
        vues.append(empreinte)
        return True

    sortie = dict(resultat)
    for champ in ORDRE_CHAMPS:
        valeur = resultat.get(champ)
        if isinstance(valeur, str) and valeur.strip():
            phrases = _phrases(valeur)
            gardees = [p for i, p in enumerate(phrases) if garder(p, i == 0 and champ == "resume")]
            sortie[champ] = _couper_annonce(_corriger_elision(" ".join(gardees)))
        elif isinstance(valeur, list):
            sortie[champ] = [_corriger_elision(e) for e in valeur
                             if isinstance(e, str) and garder(e, False)]
    return sortie


def retenir(resultat):
    """Nettoie d'abord, juge ensuite. Renvoie la version publiable, ou None.

    L'ordre importe : une fiche dont le résumé s'achève sur « Voici les détails
    clés : » est récupérable — la phrase d'annonce se coupe et le reste tient. La
    juger avant de la nettoyer la ferait rejeter à tort. Cette fonction est le seul
    juge, utilisé à la fois pour décider de publier et pour décider de mettre en
    cache : les deux décisions ne peuvent donc pas diverger.
    """
    if not isinstance(resultat, dict):
        return None
    propre = dedoublonner(resultat)
    return propre if plausible(propre) else None


INVITE_GLOBALE = (
    "À partir de cet inventaire, rédige une compréhension d'ensemble de "
    "l'installation, en Markdown, avec ces sections :\n"
    "Par exception à la consigne générale, cette réponse-ci est "
    "structurée : reprends exactement les cinq titres ci-dessous, sans y "
    "ajouter de description, et sous chacun du texte suivi ou des listes "
    "courtes.\n"
    "## Organisation générale\n"
    "Zones, hiérarchie des pièces, logique d'ensemble.\n"
    "## Sous-systèmes\n"
    "Éclairage, volets, sécurité, énergie, notifications, présence : pour "
    "chacun, comment il est construit. Un équipement appartient au "
    "sous-système dont il remplit la fonction, à un seul, et n'apparaît "
    "qu'une fois par liste : un volet roulant n'est pas de la présence, un "
    "détecteur de fumée n'est pas de l'énergie. Mieux vaut une liste courte "
    "et juste qu'un inventaire.\n"
    "## Conventions observées\n"
    "Nommage, usage des équipements virtuels, rôle des variables.\n"
    "## Dépendances critiques\n"
    "Ce dont beaucoup de choses dépendent, et ce que sa perte entraînerait.\n"
    "## À reproduire en priorité ailleurs\n"
    "Ce qui porte le fonctionnel.\n"
    "Sois précis et concis : cite les noms réels, pas de généralités. "
    "**Six cents mots au total, pas davantage** : c'est une synthèse, pas un "
    "inventaire. Cinq exemples au maximum par sous-système, choisis parmi les "
    "plus représentatifs — l'inventaire complet est déjà dans l'export, le "
    "répéter ici ne renseigne personne et fait perdre la fin du texte.")


# --------------------------------------------------------------------------- #
#  Orchestration
# --------------------------------------------------------------------------- #
def rediger(modele, roles, profondeurs, redacteur: Redacteur, limite: int = 0,
            log=print, confidentialite=None) -> dict:
    """Retourne {("eq"|"sc", id): texte} et la compréhension globale.

    `confidentialite` est le Redactor de l'export : ses règles de masquage et de
    vie privée s'appliquent aux dossiers de faits avant transmission.
    """
    inventaire = expurger(digest(modele, roles, profondeurs), confidentialite)
    log(f"dossier d'inventaire : {len(inventaire)} caractères")

    # La borne posée dans l'invite — six cents mots — réduit la longueur typique sans
    # la garantir : un tirage sur deux la respecte, l'autre fonce vers le plafond. Or
    # cette synthèse devient le préfixe des appels suivants, donc une version amputée
    # les dégrade tous. On retente une fois : un second tirage suffit d'ordinaire, et
    # le budget par tentative reste modeste pour que l'échec ne coûte pas dix minutes.
    globale = None
    for tentative in (1, 2):
        globale = redacteur.rediger(
            prefixe=CONSIGNE + "\n\n" + inventaire,
            faits=INVITE_GLOBALE,
            max_tokens=BUDGET_GLOBALE,
            etiquette=f"compréhension globale{'' if tentative == 1 else ' (reprise)'}")
        if not redacteur.dernier_tronque:
            break
        if tentative == 1:
            log("  compréhension globale trop longue et coupée — seconde tentative")
        else:
            log("  compréhension globale coupée deux fois — elle sert quand même de "
                "contexte, mais tronquée ; réduire la borne de mots dans "
                "INVITE_GLOBALE si cela se reproduit")

    prefixe = CONSIGNE + "\n\n" + inventaire
    if globale:
        prefixe += "\n\nCOMPRÉHENSION D'ENSEMBLE DÉJÀ ÉTABLIE :\n" + globale

    textes = {}
    equipements = sorted(modele.equipements, key=lambda e: int(e))
    scenarios = sorted(modele.scenarios, key=lambda s: int(s))
    if limite:
        equipements, scenarios = equipements[:limite], scenarios[:limite]

    for indice, eq_id in enumerate(equipements, 1):
        nom = modele.equipements[eq_id]["name"]
        resultat = redacteur.rediger(
            prefixe=prefixe,
            faits=expurger(paquet_equipement(modele, eq_id, roles), confidentialite),
            schema=SCHEMA_EQUIPEMENT, max_tokens=1200,
            etiquette=f"équipement {nom} #{eq_id}",
            valider=lambda r: retenir(r) is not None)
        propre = retenir(resultat)
        if propre:
            textes[("eq", eq_id)] = propre
        elif resultat:
            log(f"  fiche écartée (rédaction dégénérée) : {nom} #{eq_id} — "
                f"le rôle déduit est conservé")
        if indice % 25 == 0:
            log(f"  {indice}/{len(equipements)} équipements rédigés")

    for indice, sc_id in enumerate(scenarios, 1):
        nom = modele.scenarios[sc_id]["scenario"]["name"]
        resultat = redacteur.rediger(
            prefixe=prefixe,
            faits=expurger(paquet_scenario(modele, sc_id), confidentialite),
            schema=SCHEMA_SCENARIO, max_tokens=1600,
            etiquette=f"scénario {nom} #{sc_id}",
            valider=lambda r: retenir(r) is not None)
        propre = retenir(resultat)
        if propre:
            textes[("sc", sc_id)] = propre
        elif resultat:
            log(f"  fiche écartée (rédaction dégénérée) : {nom} #{sc_id} — "
                f"la nature déduite est conservée")
        if indice % 25 == 0:
            log(f"  {indice}/{len(scenarios)} scénarios rédigés")

    lots = lots_variables(modele)
    if limite:
        lots = lots[:1]
    for rang, lot in enumerate(lots, 1):
        resultat = redacteur.rediger(
            prefixe=prefixe,
            faits=expurger(paquet_variables(modele, lot), confidentialite),
            schema=SCHEMA_VARIABLES, max_tokens=2000,
            etiquette=f"variables {rang}/{len(lots)}")
        rendus = {e.get("nom") for e in (resultat or {}).get("variables", [])}
        for entree in (resultat or {}).get("variables", []):
            if entree.get("nom"):
                textes[("var", entree["nom"])] = {"description": entree.get("description", "")}
        manquantes = [n for n in lot if n not in rendus]
        if manquantes:
            log(f"  variables non décrites dans le lot {rang} : {', '.join(manquantes)}")

    return {"globale": globale, "textes": textes,
            "depense": redacteur.depense.resume(redacteur.modele)}
