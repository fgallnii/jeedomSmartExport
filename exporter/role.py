"""Déduction du rôle d'un équipement, et de sa place dans la chaîne.

Rien n'est déclaré dans Jeedom : `generic_type` est vide sur 195 équipements
sur 198, et les catégories ne couvrent qu'un tiers du parc. Le rôle est donc
**inféré** à partir de plusieurs indices convergents, et toujours restitué avec
les indices qui l'ont produit — pour qu'un lecteur puisse juger de sa fiabilité
au lieu de le prendre pour une donnée d'origine.
"""
from __future__ import annotations

import re
from collections import Counter

# Plugins qui pilotent du matériel radio, par opposition aux services réseau
PLUGINS_RADIO = {"zwavejs": "Z-Wave", "z2m": "Zigbee", "rfxcom": "RF 433 MHz",
                 "deconz": "Zigbee"}
PLUGINS_SERVICE = {
    "networks": "supervision réseau", "Monitoring": "supervision système",
    "weather": "météo", "vigilancemeteo": "vigilance météo", "signal": "messagerie",
    "docker2": "conteneurs", "grdfConnect": "relevé gaz", "helloWatt": "relevé énergie",
    "mqtt2": "passerelle MQTT", "homebridge": "passerelle HomeKit",
    "connectlife": "électroménager", "roborock": "aspirateur", "pylips": "téléviseur",
    "AndroidTV": "téléviseur", "Freebox_OS": "box internet", "sshmanager": "administration",
    "alarm": "alarme", "JeedomMCP": "interface IA",
}

# Types génériques de commande → fonction domotique
FONCTIONS = [
    (("PRESENCE", "OCCUPANCY"), "détection de présence"),
    (("OPENING", "DOOR", "WINDOW"), "détection d'ouverture"),
    (("LIGHT_ON", "LIGHT_OFF", "LIGHT_STATE", "LIGHT_SLIDER", "BRIGHTNESS"), "éclairage"),
    (("FLAP_UP", "FLAP_DOWN", "FLAP_STATE", "FLAP_SLIDER"), "volet roulant"),
    (("TEMPERATURE", "THERMOSTAT"), "température"),
    (("HUMIDITY",), "humidité"),
    (("POWER", "CONSUMPTION", "ENERGY"), "mesure d'énergie"),
    (("SMOKE", "FLOOD", "GAS"), "détection d'incident"),
    (("LOCK", "BARRIER"), "ouvrant motorisé"),
    (("BRIGHTNESS_SENSOR", "LUMINOSITY"), "mesure de luminosité"),
]
# Attributs : caractérisent l'équipement sans constituer sa fonction
ATTRIBUTS = {"BATTERY": "sur pile", "LINK_QUALITY": "qualité de liaison suivie"}
CATEGORIES = {"light": "éclairage", "security": "sécurité", "heating": "chauffage",
              "energy": "énergie", "automatism": "automatisme",
              "multimedia": "multimédia"}
MOTS_CLES = [
    (("volet", "vr", "store"), "volet roulant"),
    (("plafond", "lampe", "led", "ruban", "spot", "eclairage", "éclairage"), "éclairage"),
    (("motion", "presence", "présence"), "détection de présence"),
    (("porte", "fenetre", "fenêtre", "ouverture", "sensor porte"), "détection d'ouverture"),
    (("smoke", "fumee", "fumée"), "détection de fumée"),
    (("water", "fuite", "inondation"), "détection de fuite"),
    (("prise", "relay", "switch", "interrupteur"), "commutation"),
    (("camera", "caméra"), "vidéosurveillance"),
    (("telco", "remote", "telecommande", "télécommande"), "télécommande"),
    (("spa", "vmc", "chaudiere", "chaudière"), "équipement technique"),
]


def etage(modele, eq_id: str, profondeurs: dict) -> tuple[str, str]:
    """(étage, justification) — position dans la chaîne d'abstraction."""
    equipement = modele.equipements[eq_id]
    plugin = equipement.get("eqType_name")
    profondeur = profondeurs.get(eq_id, 0)
    if plugin in PLUGINS_RADIO:
        return "matériel", f"module {PLUGINS_RADIO[plugin]} piloté par le plugin {plugin}"
    if plugin in PLUGINS_SERVICE:
        return "service", f"{PLUGINS_SERVICE[plugin]} (plugin {plugin})"
    if plugin == "virtual":
        if profondeur == 0:
            return "virtuel autonome", "équipement virtuel sans source interne"
        if profondeur == 1:
            return "abstraction", "reflet fonctionnel d'un ou plusieurs modules matériels"
        return "agrégat", (f"agrège des équipements eux-mêmes dérivés "
                           f"(profondeur {profondeur})")
    return "autre", f"plugin {plugin}"


def profondeur_abstraction(modele) -> dict:
    """Profondeur de chaque équipement dans le graphe des calculs internes."""
    dependances = {}
    for eq_id in modele.equipements:
        cibles = set()
        for commande in modele.par_equipement.get(eq_id, []):
            for arete in modele.sortantes.get(f"cmd:{commande['id']}", []):
                if arete.relation in ("calcul", "reflet") and arete.cible.startswith("cmd:"):
                    autre = modele.commandes.get(arete.cible.split(":", 1)[1])
                    if autre and str(autre["eqLogic_id"]) != eq_id:
                        cibles.add(str(autre["eqLogic_id"]))
        dependances[eq_id] = cibles

    profondeurs, en_cours = {}, set()

    def calculer(eq_id: str) -> int:
        if eq_id in profondeurs:
            return profondeurs[eq_id]
        if eq_id in en_cours:      # cycle : on borne pour ne pas boucler
            return 0
        en_cours.add(eq_id)
        sources = dependances.get(eq_id) or set()
        valeur = 0 if not sources else 1 + max(calculer(s) for s in sources)
        en_cours.discard(eq_id)
        profondeurs[eq_id] = valeur
        return valeur

    for eq_id in modele.equipements:
        calculer(eq_id)
    return profondeurs


def fonctions(modele, eq_id: str) -> tuple[list, list]:
    """(fonctions déduites, indices ayant servi)."""
    equipement = modele.equipements[eq_id]
    commandes = modele.par_equipement.get(eq_id, [])
    trouvees, indices = [], []

    generiques = {c.get("generic_type") for c in commandes if c.get("generic_type")}
    for motifs, libelle in FONCTIONS:
        if generiques & set(motifs):
            trouvees.append(libelle)
            indices.append(f"types génériques {', '.join(sorted(generiques & set(motifs)))}")

    categories = [CATEGORIES[k] for k, v in (equipement.get("category") or {}).items()
                  if str(v) not in ("0", "") and k in CATEGORIES]
    if categories:
        indices.append(f"catégories {', '.join(categories)}")
        for categorie in categories:
            if categorie not in trouvees:
                trouvees.append(categorie)

    # Le nom des commandes est souvent plus explicite que les métadonnées :
    # un module Zigbee dont la commande s'appelle « Ouverture » est un capteur
    # d'ouverture, même si son `generic_type` est vide.
    noms = " ".join([(equipement.get("name") or "")]
                    + [c.get("name") or "" for c in commandes]).lower()
    for motifs, libelle in MOTS_CLES:
        # Frontières de mots obligatoires : « vr » ne doit pas matcher au milieu
        # d'un autre mot et transformer une prise en volet roulant.
        touche = next((m for m in motifs
                       if re.search(rf"\b{re.escape(m)}\b", noms)), None)
        if touche and libelle not in trouvees:
            trouvees.append(libelle)
            indices.append(f"intitulés (« {touche} »)")

    sous_types = Counter(f"{c.get('type')}/{c.get('subType')}" for c in commandes)
    pilotable = any(c.get("type") == "action" for c in commandes)
    mesures = {c.get("unite") for c in commandes if c.get("unite")}
    if mesures:
        indices.append(f"unités {', '.join(sorted(mesures)[:5])}")
    indices.append(f"{len(commandes)} commandes ({', '.join(f'{k}×{v}' for k, v in sous_types.most_common(3))})")
    if not trouvees:
        trouvees.append("pilotable" if pilotable else "remontée d'informations")
    return trouvees, indices


def phrase(modele, eq_id: str, profondeurs: dict) -> dict:
    """Rôle déduit, prêt à rendre."""
    niveau, justification = etage(modele, eq_id, profondeurs)
    listes, indices = fonctions(modele, eq_id)
    equipement = modele.equipements[eq_id]
    materiel = _materiel(modele, equipement)
    attributs = sorted({
        libelle for commande in modele.par_equipement.get(eq_id, [])
        for motif, libelle in ATTRIBUTS.items()
        if commande.get("generic_type") == motif
    })
    resume = ", ".join(listes[:3])
    if attributs:
        resume += f" ({', '.join(attributs)})"
    if materiel:
        resume += f" — {materiel}"
    confiance = "élevée" if any("types génériques" in i for i in indices) else (
        "moyenne" if any("catégories" in i for i in indices) else "faible")
    return {"etage": niveau, "justification": justification, "fonctions": listes,
            "attributs": attributs,
            "resume": resume, "indices": indices, "confiance": confiance,
            "materiel": materiel}


def _materiel(modele, equipement: dict) -> str:
    configuration = equipement.get("configuration") or {}
    marque = configuration.get("manufacturer") or configuration.get("vendor")
    modele_produit = (configuration.get("model") or configuration.get("device")
                      or configuration.get("product_name"))
    if marque and modele_produit:
        return f"{marque} {modele_produit}"
    return modele_produit or marque or ""
