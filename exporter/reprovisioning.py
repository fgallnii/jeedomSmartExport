"""Synthèse actionnable : guide de reconstruction et tableaux machine.

Cette étape ne collecte rien : elle croise ce que les précédentes ont déposé dans
`run.data` pour produire le mode opératoire de restauration et un inventaire
exploitable par un outil ou une IA.
"""
from __future__ import annotations

import csv
import io

from .markdown import front_matter, heading, table

DIR = "10-reprovisioning"


def run_stage(run) -> dict:
    jeedom = run.data.get("jeedom") or {}
    zigbee = run.data.get("zigbee") or {}
    zwave = run.data.get("zwave") or {}
    equipements = jeedom.get("equipements") or {}
    if not equipements:
        raise RuntimeError("étape Jeedom non exécutée : aucun équipement à croiser")

    lignes = _croiser(equipements, zigbee, zwave)
    run.write_text(f"{DIR}/equipements.csv", _csv(lignes))
    run.write_json(f"{DIR}/mapping-jeedom-zwave-zigbee.json", lignes)
    run.write_text(f"{DIR}/GUIDE.md", _guide(run, lignes, zigbee, zwave))
    return {"equipements_croises": len(lignes),
            "avec_zigbee": sum(1 for l in lignes if l["ieee_zigbee"]),
            "avec_zwave": sum(1 for l in lignes if l["node_zwave"])}


def _croiser(equipements: dict, zigbee: dict, zwave: dict) -> list[dict]:
    from .jeedom import _ieee, _materiel, _protocole

    par_ieee = zigbee.get("par_ieee") or {}
    par_node = zwave.get("par_node") or {}
    lignes = []
    for entry in sorted(equipements.values(),
                        key=lambda e: (e["piece"], str(e["eq"].get("name")))):
        equipement = entry["eq"]
        protocole = _protocole(equipement)
        marque, modele, reference = _materiel(equipement)
        ieee = _ieee(equipement.get("logicalId")) if protocole == "zigbee" else ""
        node = str(equipement.get("logicalId") or "") if protocole == "z-wave" else ""
        device = par_ieee.get(ieee) or {}
        definition = device.get("definition") or {}
        lignes.append({
            "piece": entry["piece"],
            "chemin_piece": entry["chemin"],
            "equipement": equipement.get("name"),
            "id_jeedom": equipement.get("id"),
            "plugin": equipement.get("eqType_name"),
            "protocole": protocole,
            "marque": marque or definition.get("vendor") or "",
            "modele": modele or definition.get("model") or "",
            "reference": reference or "",
            "identifiant_logique": equipement.get("logicalId") or "",
            "ieee_zigbee": ieee if ieee in par_ieee else "",
            "nom_zigbee": device.get("friendly_name") or "",
            "node_zwave": node if node in par_node else "",
            "nom_zwave": (par_node.get(node) or {}).get("name") or "",
            "commandes": len(entry["commandes"]),
            "actif": bool(int(equipement.get("isEnable") or 0)),
            "fiche": f"02-equipements/{entry['fiche']}",
        })
    return lignes


def _csv(lignes: list[dict]) -> str:
    if not lignes:
        return ""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(lignes[0].keys()),
                            delimiter=";", lineterminator="\n")
    writer.writeheader()
    writer.writerows(lignes)
    return buffer.getvalue()


def _guide(run, lignes: list[dict], zigbee: dict, zwave: dict) -> str:
    etapes = run.manifest.get("etapes") or {}
    faits = {nom: entry for nom, entry in etapes.items()}
    zigbee_count = sum(1 for l in lignes if l["ieee_zigbee"])
    zwave_count = sum(1 for l in lignes if l["node_zwave"])
    nvm_age = (faits.get("zwave") or {}).get("nvm_age_jours")

    out = [front_matter({"type": "guide-reprovisioning",
                         "equipements": len(lignes)})]
    out.append("# Guide de reconstruction\n\n")
    out.append(
        "Mode opératoire pour reconstruire l'installation à partir de cet export, "
        "du cas le plus simple (restauration à l'identique) au plus lourd "
        "(migration vers une autre solution domotique).\n"
    )

    out.append(heading(2, "Ce que contient l'export"))
    out.append(table(
        ["Étape", "Statut", "Résultat"],
        [[entry.get("libelle"), entry.get("statut"),
          ", ".join(f"{k}={v}" for k, v in entry.items()
                    if k not in ("libelle", "statut", "debut", "fin", "erreur"))
          or entry.get("erreur") or "—"]
         for entry in etapes.values()],
    ))

    out.append(heading(2, "Couverture de la sauvegarde"))
    out.append(
        "Inventaire de ce qui est nécessaire pour reconstruire l'installation, et "
        "de l'endroit où le trouver dans cet export.\n\n"
    )
    out.append(table(
        ["Élément", "Sauvegardé", "Emplacement"],
        [
            ["Matériel, OS, dongles USB et leurs chemins stables", "oui",
             "`00-systeme/materiel.md`"],
            ["Version du cœur, configuration globale", "oui", "`00-systeme/jeedom.md`"],
            ["Plugins : versions, sources, configuration complète", "oui",
             "`00-systeme/plugins.md` et `00-systeme/plugins/*.md`"],
            ["Comptes utilisateurs (empreintes dans le fichier de secrets)", "oui",
             "`00-systeme/utilisateurs.md`"],
            ["Tâches planifiées et écouteurs d'évènements", "oui",
             "`00-systeme/taches-planifiees.md`"],
            ["Design, vues, widgets et CSS personnalisés", "inventaire + fichiers",
             "`00-systeme/interfaces.md`, archive ciblée"],
            ["Fonctions PHP personnalisées appelées par les scénarios", "oui",
             "`00-systeme/php-personnalise/`"],
            ["Pièces et arborescence des lieux", "oui", "`01-lieux/`"],
            ["Équipements, commandes, seuils, configuration", "oui", "`02-equipements/`"],
            ["Scénarios : déclencheurs, conditions, actions, code PHP", "oui",
             "`03-scenarios/`"],
            ["Variables", "oui", "`04-variables/`"],
            ["Interactions vocales", "oui si présentes", "`05-interactions/`"],
            ["Z-Wave : NVM du contrôleur", "oui", "`06-zwave/raw/nvm/`"],
            ["Z-Wave : clés S0/S2", "oui", "fichier de secrets"],
            ["Z-Wave : paramètres et associations de chaque module", "oui",
             "`06-zwave/noeuds/*.md`"],
            ["Z-Wave : réglages et cache de Zwave-JS-UI", "oui",
             "`06-zwave/raw/store/`"],
            ["Zigbee : identité réseau du coordinateur", "oui",
             "`07-zigbee/raw/store/coordinator_backup.json`"],
            ["Zigbee : clé réseau", "oui", "fichier de secrets"],
            ["Zigbee : équipements appairés, options, convertisseurs externes", "oui",
             "`07-zigbee/`"],
            ["Broker MQTT : configuration et ACL", "oui si `mqtt.enabled`",
             "archive ciblée"],
            ["Base de données : configuration", "oui",
             "`08-base-de-donnees/jeedom-config.sql.gz`"],
            ["Base de données : historique des mesures", "selon `dump_history`",
             "`08-base-de-donnees/jeedom-history.sql.gz`"],
            ["Filesystem : sauvegarde native Jeedom", "oui", "`09-filesystem/`"],
            ["Filesystem : configuration et données des plugins", "oui",
             "`09-filesystem/config-et-plugins.tar.gz`"],
        ],
    ))
    out.append(heading(3, "Hors périmètre assumé"))
    out.append(table(
        ["Élément", "Pourquoi", "Comment y pallier"],
        [
            ["Système d'exploitation de l'hôte", "un export de configuration n'est "
             "pas une image disque",
             "réinstaller Debian puis Jeedom ; `00-systeme/materiel.md` donne les "
             "versions et paquets de référence"],
            ["Binaires et dépendances des plugins (node_modules)",
             "volumineux et reconstruits à l'installation",
             "réinstaller les plugins aux versions listées"],
            ["Comptes et mots de passe en clair",
             "les empreintes ne sont pas réversibles",
             "les redéfinir à la restauration"],
            ["Firmwares des modules Z-Wave et Zigbee",
             "ils résident dans les équipements eux-mêmes",
             "les versions sont documentées pour vérification après restauration"],
            ["État instantané des capteurs",
             "une sauvegarde n'est pas une photo temps réel",
             "les dernières valeurs connues figurent dans les fiches"],
        ],
    ))

    out.append(heading(2, "1. Restauration à l'identique"))
    out.append(
        "1. Installer Jeedom dans la même version que celle relevée dans "
        "`00-systeme/jeedom.md`.\n"
        "2. Restaurer la sauvegarde native depuis `09-filesystem/` "
        "(Réglages → Système → Sauvegardes). Elle rétablit le cœur, les plugins "
        "et la base.\n"
        "3. Si la base doit être rechargée séparément, utiliser "
        "`08-base-de-donnees/jeedom-config.sql.gz` puis, au besoin, "
        "`jeedom-history.sql.gz`.\n"
        "4. Réinjecter les secrets (clés API, identifiants MQTT, clés Z-Wave S2, "
        "clé réseau Zigbee) depuis le fichier de secrets produit hors export.\n"
        "5. Vérifier les compteurs : "
        f"{len(lignes)} équipements, {sum(l['commandes'] for l in lignes)} commandes, "
        f"{(faits.get('jeedom') or {}).get('scenarios', '?')} scénarios.\n"
    )

    out.append(heading(2, "2. La clé Z-Wave a grillé"))
    out.append(
        "L'identité du réseau (`home ID`, clés de chiffrement, table des nœuds) vit "
        "dans la mémoire de la clé USB, pas dans Jeedom.\n\n"
        "- **Avec une sauvegarde NVM** (`06-zwave/raw/nvm/`) : insérer une clé du "
        "même type, restaurer la NVM depuis Zwave-JS-UI (Settings → Backup / "
        f"Restore). Les {zwave_count} modules reviennent sans réappairage.\n"
        "- **Sans sauvegarde exploitable** : exclure puis réappairer chaque module, "
        "puis réappliquer les paramètres de configuration listés dans "
        "`06-zwave/noeuds/*.md` (colonnes N° / Valeur), ainsi que les associations.\n"
    )
    if nvm_age is not None and nvm_age > 30:
        out.append(
            f"\n> ⚠ La sauvegarde NVM présente a **{nvm_age} jours**. Tout module "
            "appairé depuis serait absent après restauration. En produire une "
            "nouvelle est la première action à mener après lecture de cet export.\n"
        )

    out.append(heading(2, "3. La clé Zigbee a grillé"))
    out.append(
        "- Restaurer `coordinator_backup.json` (`07-zigbee/raw/store/`) sur la "
        "nouvelle clé : Zigbee2MQTT réutilise alors la même clé réseau, le même "
        f"PAN ID et le même canal, et les {zigbee_count} équipements se "
        "reconnectent seuls.\n"
        "- Le remplacement par un coordinateur d'une autre famille (ConBee → "
        "Sonoff, par exemple) impose de changer `serial.adapter` dans "
        "`configuration.yaml`, et la restauration du backup peut être refusée : "
        "prévoir dans ce cas un réappairage complet.\n"
        "- Les noms conviviaux et options par équipement se retrouvent dans "
        "`configuration.yaml` et dans `07-zigbee/peripheriques/*.md`.\n"
    )

    out.append(heading(2, "4. Migration vers une autre solution domotique"))
    out.append(
        "`equipements.csv` et `mapping-jeedom-zwave-zigbee.json` donnent, pour "
        "chaque équipement : pièce, marque, modèle, protocole, identifiant réseau "
        "(IEEE Zigbee ou node ID Z-Wave) et nombre de commandes.\n\n"
        "Ordre conseillé :\n\n"
        "1. Reprendre les deux réseaux radio en réutilisant les clés existantes "
        "(NVM Z-Wave et `coordinator_backup.json` Zigbee) : les équipements sont "
        "alors immédiatement visibles par la nouvelle solution.\n"
        "2. Recréer les pièces d'après `01-lieux/`.\n"
        "3. Recréer les équipements en s'appuyant sur les fiches "
        "`02-equipements/<piece>/<equipement>.md`, qui listent les commandes avec "
        "leur type, sous-type, unité et type générique.\n"
        "4. Réimplémenter la logique d'après `03-scenarios/` — la structure "
        "conditions/actions y est explicite, le code PHP inline devant être "
        "transposé.\n"
        "5. Recréer les variables de `04-variables/` avant les scénarios qui les "
        "utilisent.\n"
    )

    out.append(heading(2, "5. Points de vigilance"))
    vigilance = [
        ["Sauvegarde NVM", f"{nvm_age} jours" if nvm_age is not None else "à vérifier",
         "Sans NVM à jour, un remplacement de clé Z-Wave impose de réappairer"],
        ["Secrets", f"mode `{run.redactor.mode}`",
         "Les .md sont masqués ; les valeurs réelles sont hors du dossier d'export"],
        ["Plugins tiers", "voir 00-systeme/plugins.md",
         "Un plugin non présent sur le market doit être récupéré à sa source"],
        ["Code PHP des scénarios", "voir 03-scenarios",
         "Non portable hors Jeedom : à réécrire en cas de migration"],
        ["Historique des mesures",
         "exporté" if (faits.get("base") or {}).get("dump_history_octets")
         else "non exporté", "Sans lui, les courbes repartent de zéro"],
    ]
    out.append(table(["Sujet", "État", "Conséquence"], vigilance))
    return "".join(out)
