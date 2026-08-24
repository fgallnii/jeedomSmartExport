"""Modèle et graphe de dépendances, construits hors ligne depuis un export.

Aucun accès au serveur : tout est reconstitué depuis les fichiers `raw/` d'un
dossier d'export. L'analyse est donc rejouable à l'identique et reproductible.

Les références entre éléments prennent des formes hétérogènes dans Jeedom, et
toutes sont exploitées :

- `#1234#` dans les expressions et les configurations de commandes ;
- `#[Pièce][Équipement][Commande]#` dans les scénarios, forme dominante ;
- `cmd::byString("#[…]#")` dans le code PHP ;
- `$scenario->setData('NOM')` / `getData('NOM')` / `variable('NOM')` pour les
  variables globales ;
- `scenario_id` dans les actions, `scenario::byId(…)` dans le code.

Le sens de la relation n'est pas dans la référence mais dans le **type de la
commande citée** : une commande `info` est lue, une commande `action` est
actionnée. C'est ce qui permet de distinguer lecture et écriture sans analyser
la sémantique du code.
"""
from __future__ import annotations

import glob
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

REF_ID = re.compile(r"#(\d+)#")
REF_NOM = re.compile(r"#\[([^\]#]+)\]\[([^\]#]+)\]\[([^\]#]+)\]#")
REF_SCENARIO = re.compile(r'"scenario_id"\s*:\s*"?(\d+)|scenario::byId\((\d+)\)')
VAR_ECRIT = re.compile(r"setData\(\s*\\?['\"]([A-Za-z0-9_]+)")
VAR_LIT = re.compile(r"getData\(\s*\\?['\"]([A-Za-z0-9_]+)|variable\(\s*\\?['\"]?([A-Za-z0-9_]+)")

# Clés de configuration de commande qui portent une dépendance, et sa nature
CLES_DEPENDANCE = {
    "calcul": "calcul",
    "infoName": "reflet",
    "value": "reflet",
}


@dataclass
class Arete:
    """Une dépendance orientée entre deux éléments."""
    source: str
    cible: str
    relation: str
    contexte: str = ""
    expression: str = ""

    def clef(self) -> tuple:
        return (self.source, self.cible, self.relation, self.contexte)


@dataclass
class Anomalie:
    genre: str
    element: str
    detail: str


@dataclass
class Modele:
    """Tout l'export chargé en mémoire, plus les index de résolution."""
    racine: Path
    equipements: dict = field(default_factory=dict)
    commandes: dict = field(default_factory=dict)
    scenarios: dict = field(default_factory=dict)
    variables: dict = field(default_factory=dict)
    objets: dict = field(default_factory=dict)
    taches: list = field(default_factory=list)
    ecouteurs: list = field(default_factory=list)
    interfaces: dict = field(default_factory=dict)
    zwave: dict = field(default_factory=dict)
    zigbee: dict = field(default_factory=dict)
    fiches: dict = field(default_factory=dict)          # id équipement → chemin de fiche statique
    par_equipement: dict = field(default_factory=lambda: defaultdict(list))
    index_noms: dict = field(default_factory=lambda: defaultdict(list))
    aretes: list = field(default_factory=list)
    anomalies: list = field(default_factory=list)
    sortantes: dict = field(default_factory=lambda: defaultdict(list))
    entrantes: dict = field(default_factory=lambda: defaultdict(list))

    # -- identités ---------------------------------------------------------
    def piece(self, equipement: dict) -> str:
        objet = self.objets.get(str(equipement.get("object_id"))) or {}
        return objet.get("nom") or "Sans pièce"

    def chemin_piece(self, equipement: dict) -> str:
        objet = self.objets.get(str(equipement.get("object_id"))) or {}
        return objet.get("chemin") or "Sans pièce"

    def equipement_de(self, cmd_id) -> dict | None:
        commande = self.commandes.get(str(cmd_id))
        return self.equipements.get(str(commande["eqLogic_id"])) if commande else None

    def reference_cmd(self, cmd_id) -> str:
        """`Nom, `#[Pièce][Équipement][Commande]#`, `#id#`` — convention retenue."""
        commande = self.commandes.get(str(cmd_id))
        if not commande:
            return f"`#{cmd_id}#` (commande inconnue)"
        equipement = self.equipement_de(cmd_id)
        if not equipement:
            return f"{commande['name']}, `#{cmd_id}#`"
        return (f"{commande['name']}, `#[{self.piece(equipement)}]"
                f"[{equipement['name']}][{commande['name']}]#`, `#{cmd_id}#`")

    def nom_court(self, noeud: str) -> str:
        genre, _, identifiant = noeud.partition(":")
        if genre == "cmd":
            commande = self.commandes.get(identifiant)
            equipement = self.equipement_de(identifiant)
            if commande and equipement:
                return f"{equipement['name']} › {commande['name']}"
            return f"commande #{identifiant}#"
        if genre == "eq":
            equipement = self.equipements.get(identifiant)
            return equipement["name"] if equipement else f"équipement {identifiant}"
        if genre == "sc":
            scenario = self.scenarios.get(identifiant)
            return scenario["scenario"]["name"] if scenario else f"scénario {identifiant}"
        if genre == "var":
            return identifiant
        if genre == "obj":
            return (self.objets.get(identifiant) or {}).get("nom", identifiant)
        if genre == "ecouteur":
            ecouteur = next((e for e in self.ecouteurs
                             if str(e.get("id")) == identifiant), None)
            return (f"écouteur {ecouteur.get('class')}::{ecouteur.get('function')}"
                    if ecouteur else f"écouteur {identifiant}")
        if genre == "tache":
            tache = next((t for t in self.taches if str(t.get("id")) == identifiant), None)
            return (f"tâche {tache.get('class')}::{tache.get('function')}"
                    if tache else f"tâche {identifiant}")
        if genre == "plan":
            plan = next((d for d in (self.interfaces.get("design") or [])
                         if str(d.get("id")) == identifiant), None)
            return f"Design « {plan.get('name')} »" if plan else f"Design {identifiant}"
        if genre == "vue":
            vue = next((v for v in (self.interfaces.get("vues") or [])
                        if str(v.get("id")) == identifiant), None)
            return f"vue « {vue.get('name')} »" if vue else f"vue {identifiant}"
        return noeud

    def genre_lisible(self, noeud: str) -> str:
        return {"eq": "équipement", "cmd": "commande", "sc": "scénario",
                "var": "variable", "obj": "pièce", "vue": "vue", "plan": "design",
                "tache": "tâche", "ecouteur": "écouteur"}.get(noeud.split(":")[0], "élément")

    def traduire(self, expression: str) -> str:
        """Remplace les `#1234#` d'une expression par leur écriture conviviale."""
        if not isinstance(expression, str):
            return expression

        def remplacer(correspondance):
            cmd_id = correspondance.group(1)
            commande = self.commandes.get(cmd_id)
            equipement = self.equipement_de(cmd_id)
            if not (commande and equipement):
                return correspondance.group(0)
            return (f"#[{self.piece(equipement)}][{equipement['name']}]"
                    f"[{commande['name']}]#")

        return REF_ID.sub(remplacer, expression)


# --------------------------------------------------------------------------- #
#  Chargement
# --------------------------------------------------------------------------- #
def charger(racine: Path) -> Modele:
    racine = Path(racine)
    if not (racine / "MANIFEST.json").is_file():
        raise FileNotFoundError(
            f"{racine} ne ressemble pas à un export (MANIFEST.json absent)"
        )
    modele = Modele(racine=racine)

    for chemin in sorted(glob.glob(str(racine / "02-equipements/*/raw/*.json"))):
        donnees = _json(chemin)
        equipement = donnees.get("equipement") or {}
        if not equipement:
            continue
        eq_id = str(equipement["id"])
        modele.equipements[eq_id] = equipement
        relatif = Path(chemin).relative_to(racine)
        modele.fiches[eq_id] = str(relatif).replace("/raw/", "/").replace(".json", ".md")
        for commande in donnees.get("commandes") or []:
            modele.commandes[str(commande["id"])] = commande
            modele.par_equipement[eq_id].append(commande)

    for chemin in sorted(glob.glob(str(racine / "03-scenarios/raw/*.json"))):
        donnees = _json(chemin)
        scenario = donnees.get("scenario") or {}
        if scenario:
            modele.scenarios[str(scenario["id"])] = donnees

    modele.variables = _json(racine / "04-variables/variables.json") or {}
    modele.objets = _json(racine / "01-lieux/raw/objets.json") or {}
    taches = _json(racine / "00-systeme/raw/taches.json") or {}
    modele.taches = taches.get("cron") or []
    modele.ecouteurs = taches.get("ecouteurs") or []
    modele.interfaces = _json(racine / "00-systeme/raw/interfaces.json") or {}

    for chemin in glob.glob(str(racine / "06-zwave/raw/noeuds/*.json")):
        noeud = _json(chemin) or {}
        if noeud.get("id") is not None:
            modele.zwave[str(noeud["id"])] = noeud
    for chemin in glob.glob(str(racine / "07-zigbee/raw/equipements/*.json")):
        peripherique = _json(chemin) or {}
        if peripherique.get("ieee_address"):
            modele.zigbee[peripherique["ieee_address"]] = peripherique

    for cmd_id, commande in modele.commandes.items():
        equipement = modele.equipements.get(str(commande["eqLogic_id"]))
        if equipement:
            clef = (_normaliser(equipement["name"]), _normaliser(commande["name"]))
            modele.index_noms[clef].append(cmd_id)
    return modele


def _json(chemin):
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    try:
        return json.loads(chemin.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return None


def _normaliser(valeur: str) -> str:
    return str(valeur or "").strip().lower()


# --------------------------------------------------------------------------- #
#  Construction du graphe
# --------------------------------------------------------------------------- #
def construire(modele: Modele) -> Modele:
    _aretes_commandes(modele)
    _aretes_equipements(modele)
    _aretes_scenarios(modele)
    _aretes_ecouteurs(modele)
    _aretes_taches(modele)
    _aretes_interfaces(modele)

    vues = set()
    uniques = []
    for arete in modele.aretes:
        if arete.clef() in vues:
            continue
        vues.add(arete.clef())
        uniques.append(arete)
        modele.sortantes[arete.source].append(arete)
        modele.entrantes[arete.cible].append(arete)
    modele.aretes = uniques
    _detecter_anomalies(modele)
    return modele


def _aretes_commandes(modele: Modele) -> None:
    """Dépendances portées par la configuration des commandes (virtuels)."""
    for cmd_id, commande in modele.commandes.items():
        configuration = commande.get("configuration") or {}
        for clef, valeur in configuration.items():
            if not isinstance(valeur, str) or not REF_ID.search(valeur):
                continue
            relation = CLES_DEPENDANCE.get(clef, "configuration")
            for cible in REF_ID.findall(valeur):
                if cible == cmd_id or cible not in modele.commandes:
                    continue
                modele.aretes.append(Arete(
                    source=f"cmd:{cmd_id}", cible=f"cmd:{cible}", relation=relation,
                    contexte=clef, expression=modele.traduire(valeur)[:300],
                ))


def _aretes_equipements(modele: Modele) -> None:
    for eq_id, equipement in modele.equipements.items():
        texte = json.dumps(equipement.get("configuration") or {}, ensure_ascii=False)
        for cible in REF_ID.findall(texte):
            if cible in modele.commandes:
                modele.aretes.append(Arete(f"eq:{eq_id}", f"cmd:{cible}",
                                           "configuration", "configuration de l'équipement"))


def _aretes_scenarios(modele: Modele) -> None:
    for sc_id, donnees in modele.scenarios.items():
        scenario = donnees["scenario"]
        source = f"sc:{sc_id}"

        for declencheur in scenario.get("trigger") or []:
            if not declencheur:
                continue
            trouve = False
            for cible in REF_ID.findall(declencheur):
                if cible in modele.commandes:
                    modele.aretes.append(Arete(source, f"cmd:{cible}", "declencheur",
                                               "déclencheur"))
                    trouve = True
            for cible in _resoudre_nom(modele, declencheur, sc_id, "déclencheur"):
                modele.aretes.append(Arete(source, f"cmd:{cible}", "declencheur",
                                           "déclencheur"))
                trouve = True
            if not trouve and declencheur.strip():
                modele.anomalies.append(Anomalie(
                    "declencheur_non_resolu", source,
                    f"déclencheur non résolu : `{declencheur[:120]}`"))

        # Le corps du scénario, hors déclencheurs déjà traités
        corps = json.dumps({"export": donnees.get("export"),
                            "configuration": scenario.get("configuration")},
                           ensure_ascii=False)

        for cible in set(REF_ID.findall(corps)):
            if cible in modele.commandes:
                modele.aretes.append(Arete(source, f"cmd:{cible}",
                                           _sens(modele, cible), "corps du scénario"))
        for cible in _resoudre_nom(modele, corps, sc_id, "corps du scénario"):
            modele.aretes.append(Arete(source, f"cmd:{cible}", _sens(modele, cible),
                                       "corps du scénario"))

        for premier, second in REF_SCENARIO.findall(corps):
            cible = premier or second
            if cible and cible in modele.scenarios and cible != sc_id:
                modele.aretes.append(Arete(source, f"sc:{cible}", "lance", "action"))

        for nom in set(VAR_ECRIT.findall(corps)):
            modele.aretes.append(Arete(source, f"var:{nom}", "ecrit", "setData"))
        for premier, second in VAR_LIT.findall(corps):
            nom = premier or second
            if nom:
                modele.aretes.append(Arete(source, f"var:{nom}", "lit", "getData"))


def _sens(modele: Modele, cmd_id: str) -> str:
    """Lecture ou action, déduit du type de la commande citée."""
    commande = modele.commandes.get(str(cmd_id)) or {}
    return "agit" if commande.get("type") == "action" else "lit"


def _resoudre_nom(modele: Modele, texte: str, sc_id: str, contexte: str) -> list:
    """Résout les références `#[Pièce][Équipement][Commande]#` d'un texte."""
    resolus = []
    for _piece, equipement, commande in set(REF_NOM.findall(texte or "")):
        clef = (_normaliser(equipement), _normaliser(commande))
        candidats = modele.index_noms.get(clef) or []
        if len(candidats) == 1:
            resolus.append(candidats[0])
        elif len(candidats) > 1:
            resolus.extend(candidats)
            modele.anomalies.append(Anomalie(
                "reference_ambigue", f"sc:{sc_id}",
                f"`#[{_piece}][{equipement}][{commande}]#` correspond à "
                f"{len(candidats)} commandes ({contexte})"))
        else:
            modele.anomalies.append(Anomalie(
                "reference_dynamique", f"sc:{sc_id}",
                f"`#[{_piece}][{equipement}][{commande}]#` introuvable — "
                f"référence probablement construite à l'exécution ({contexte})"))
    return resolus


def _aretes_ecouteurs(modele: Modele) -> None:
    for ecouteur in modele.ecouteurs:
        source = f"ecouteur:{ecouteur.get('id')}"
        evenements = ecouteur.get("event")
        if isinstance(evenements, str):
            try:
                evenements = json.loads(evenements)
            except ValueError:
                evenements = [evenements]
        for reference in evenements or []:
            for cible in REF_ID.findall(str(reference)):
                if cible in modele.commandes:
                    modele.aretes.append(Arete(source, f"cmd:{cible}", "surveille",
                                               f"{ecouteur.get('class')}::{ecouteur.get('function')}"))


def _aretes_taches(modele: Modele) -> None:
    for tache in modele.taches:
        option = tache.get("option")
        if isinstance(option, str):
            try:
                option = json.loads(option)
            except ValueError:
                option = {}
        if not isinstance(option, dict):
            continue
        for clef in ("scenario_id", "scenario", "id"):
            cible = str(option.get(clef) or "")
            if cible and cible in modele.scenarios:
                modele.aretes.append(Arete(
                    f"tache:{tache.get('id')}", f"sc:{cible}", "lance",
                    f"{tache.get('class')}::{tache.get('function')} "
                    f"({tache.get('schedule')})"))
                break


def _aretes_interfaces(modele: Modele) -> None:
    for element in modele.interfaces.get("design_elements") or []:
        genre = {"eqLogic": "eq", "cmd": "cmd", "scenario": "sc", "view": "vue"}.get(
            element.get("link_type"))
        if not genre:
            continue
        cible = f"{genre}:{element.get('link_id')}"
        existe = (genre == "eq" and str(element.get("link_id")) in modele.equipements) or \
                 (genre == "cmd" and str(element.get("link_id")) in modele.commandes) or \
                 (genre == "sc" and str(element.get("link_id")) in modele.scenarios) or \
                 genre == "vue"
        if existe:
            modele.aretes.append(Arete(f"plan:{element.get('planHeader_id')}", cible,
                                       "affiche", "Design"))
    for zone in modele.interfaces.get("zones") or []:
        modele.aretes.append(Arete(f"vue:{zone.get('view_id')}",
                                   f"zone:{zone.get('id')}", "affiche",
                                   f"zone « {zone.get('name')} » ({zone.get('type')})"))


def _detecter_anomalies(modele: Modele) -> None:
    for nom in modele.variables:
        if not modele.entrantes.get(f"var:{nom}"):
            modele.anomalies.append(Anomalie(
                "variable_orpheline", f"var:{nom}",
                "variable existante que ne cite aucun scénario"))
    citees = {a.cible.split(":", 1)[1] for a in modele.aretes if a.cible.startswith("var:")}
    for nom in sorted(citees - set(modele.variables)):
        modele.anomalies.append(Anomalie(
            "variable_inexistante", f"var:{nom}",
            "citée par un scénario mais absente de la base des variables"))
    for eq_id, equipement in modele.equipements.items():
        consommateurs = _consommateurs(modele, eq_id)
        if not consommateurs:
            modele.anomalies.append(Anomalie(
                "equipement_orphelin", f"eq:{eq_id}",
                f"aucun consommateur détecté ({equipement.get('eqType_name')})"))
        elif not int(equipement.get("isEnable") or 0):
            modele.anomalies.append(Anomalie(
                "equipement_desactive_utilise", f"eq:{eq_id}",
                f"désactivé mais référencé par {len(consommateurs)} élément(s)"))
    for sc_id, donnees in modele.scenarios.items():
        if not int(donnees["scenario"].get("isActive") or 0):
            modele.anomalies.append(Anomalie(
                "scenario_inactif", f"sc:{sc_id}",
                "scénario inactif, conservé dans la configuration"))


def _consommateurs(modele: Modele, eq_id: str) -> set:
    """Éléments qui dépendent d'un équipement, via lui-même ou ses commandes."""
    noeuds = {f"eq:{eq_id}"} | {f"cmd:{c['id']}" for c in modele.par_equipement.get(eq_id, [])}
    trouves = set()
    for noeud in noeuds:
        for arete in modele.entrantes.get(noeud, []):
            if arete.source not in noeuds:
                trouves.add(arete.source)
    return trouves


def consommateurs(modele: Modele, eq_id: str) -> set:
    return _consommateurs(modele, eq_id)


def dependances(modele: Modele, eq_id: str) -> list:
    """Arêtes sortantes d'un équipement et de ses commandes, vers l'extérieur.

    L'ordre est **déterministe**, et ce n'est pas cosmétique : ces arêtes composent
    le dossier de faits envoyé au modèle, qui sert de clé de cache. Parcourir un
    ensemble laisserait l'ordre varier d'un processus à l'autre — Python randomise
    le hachage des chaînes à chaque démarrage — et la même question poserait une clé
    différente à chaque exécution. Le cache ne resservirait jamais rien.
    """
    noeuds = {f"eq:{eq_id}"} | {f"cmd:{c['id']}" for c in modele.par_equipement.get(eq_id, [])}
    out = []
    for noeud in sorted(noeuds):
        for arete in modele.sortantes.get(noeud, []):
            if arete.cible not in noeuds:
                out.append(arete)
    return sorted(out, key=lambda a: (a.source, a.cible, a.relation))
