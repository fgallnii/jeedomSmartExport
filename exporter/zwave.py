"""Export Z-Wave à partir du store de Zwave-JS-UI (lu par SSH).

Zwave-JS-UI n'expose pas d'API REST et son canal socket.io refuse les connexions
non authentifiées : la source fiable est son dossier `store`, qui contient
- `settings.json`  : port série, clés de sécurité S0/S2, passerelle MQTT ;
- `nodes.json`     : noms donnés aux nœuds, indexés par homeId ;
- `<homeid>.jsonl` : cache du driver zwave-js (topologie, endpoints, classes de
                     commande, sécurité) sous forme de journal clé/valeur ;
- `<homeid>.values.jsonl` / `.metadata.jsonl` : valeurs courantes et leurs
                     métadonnées, dont les **paramètres de configuration** des
                     modules (classe de commande 112) et les associations (133/142) ;
- `backups/nvm/`   : sauvegardes NVM du contrôleur, seul moyen de retrouver le
                     réseau si la clé USB meurt.

Les journaux sont rejoués dans l'ordre : la dernière écriture d'une clé gagne,
une entrée sans champ `v` est une suppression.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import nvm as nvm_outil
from .markdown import NA, definition_list, front_matter, heading, slug, table
from .zwave_api import ZwaveApiError, ZwaveJsUiApi

DIR = "06-zwave"
DEFAULT_STORE = "plugins/zwavejs/data/store"
NODE_KEY = re.compile(r"^node\.(\d+)\.(.+)$")
ENDPOINT_KEY = re.compile(r"^node\.(\d+)\.endpoint\.(\d+)\.commandClass\.(\d+)$")

# Classes de commande les plus courantes ; les autres sont affichées en hexadécimal.
COMMAND_CLASSES = {
    32: "Basic", 34: "Application Status", 37: "Binary Switch", 38: "Multilevel Switch",
    39: "All Switch", 43: "Scene Activation", 44: "Scene Actuator Configuration",
    48: "Binary Sensor", 49: "Multilevel Sensor", 50: "Meter", 51: "Color Switch",
    64: "Thermostat Mode", 66: "Thermostat Operating State", 67: "Thermostat Setpoint",
    69: "Thermostat Fan Mode", 85: "Transport Service", 86: "CRC-16 Encapsulation",
    89: "Association Group Information", 90: "Device Reset Locally",
    91: "Central Scene", 94: "Z-Wave Plus Info", 96: "Multi Channel",
    98: "Door Lock", 99: "User Code", 102: "Barrier Operator", 108: "Supervision",
    112: "Configuration", 113: "Notification", 114: "Manufacturer Specific",
    115: "Powerlevel", 117: "Protection", 118: "Lock", 119: "Node Naming and Location",
    121: "Sound Switch", 122: "Firmware Update Meta Data", 128: "Battery",
    129: "Clock", 130: "Hail", 132: "Wake Up", 133: "Association", 134: "Version",
    135: "Indicator", 138: "Time", 139: "Time Parameters",
    142: "Multi Channel Association", 143: "Multi Command", 144: "Energy Production",
    152: "Security", 156: "Alarm Sensor", 159: "Security 2", 239: "Mark",
}
GENERIC_DEVICE_CLASSES = {
    1: "Remote Controller", 2: "Static Controller", 3: "AV Control Point",
    4: "Display", 6: "Thermostat", 7: "Window Covering", 8: "Repeater Slave",
    15: "Ventilation", 16: "Binary Switch", 17: "Multilevel Switch",
    18: "Remote Switch", 19: "Toggle Switch", 21: "Binary Sensor",
    22: "Multilevel Sensor", 23: "Pulse Meter", 24: "Meter", 31: "Entry Control",
    32: "Binary Sensor (notification)", 33: "Multilevel Sensor (notification)",
    48: "Meter Pulse", 49: "Multilevel Sensor", 64: "Entry Control",
    80: "Entry Control", 161: "Alarm Sensor", 208: "Appliance",
}
SECRET_SETTINGS = ("securityKeys", "securityKeysLongRange", "password", "token")


# --------------------------------------------------------------------------- #
#  Collecte
# --------------------------------------------------------------------------- #
def collect(cfg, ssh, local_raw: Path, log=print) -> dict:
    store = cfg.get("zwave_js_ui.store_path") or (
        cfg.get("jeedom.install_path", "/var/www/html").rstrip("/") + "/" + DEFAULT_STORE
    )
    if not ssh.exists(store):
        raise FileNotFoundError(
            f"store Zwave-JS-UI introuvable : {store} (renseigne zwave_js_ui.store_path)"
        )
    settings = _read_json(ssh, f"{store}/settings.json") or {}
    nodes_names = _read_json(ssh, f"{store}/nodes.json") or {}
    users = _read_json(ssh, f"{store}/users.json") or {}

    home_ids = [h for h in nodes_names] or _home_ids_from_store(ssh, store)
    home_id = home_ids[0] if home_ids else None
    if not home_id:
        raise FileNotFoundError(f"aucun homeId identifiable dans {store}")
    stem = str(home_id).replace("0x", "")
    log(f"réseau Z-Wave {home_id} (store {store})")

    caches = {}
    for suffix in ("", ".values", ".metadata"):
        remote = f"{store}/{stem}{suffix}.jsonl"
        if not ssh.exists(remote):
            continue
        local = local_raw / "store" / f"{stem}{suffix}.jsonl"
        ssh.download(remote, local)
        caches[suffix or "cache"] = _replay(local)
    log(f"cache rejoué : {len(caches.get('cache', {}))} clés, "
        f"{len(caches.get('.values', {}))} valeurs, "
        f"{len(caches.get('.metadata', {}))} métadonnées")

    live, nvm_declenchee = _collect_live(cfg, local_raw, store, ssh, log)
    nvm = _collect_nvm(ssh, store, local_raw, log, cfg)
    nvm["declenchee_par_export"] = nvm_declenchee

    return {
        "live": live,
        "store": store,
        "home_id": home_id,
        "settings": settings,
        "noms": (nodes_names.get(home_id) or {}) if isinstance(nodes_names, dict) else {},
        "utilisateurs": users,
        "cache": caches.get("cache", {}),
        "valeurs": _by_node(caches.get(".values", {})),
        "metadonnees": _by_node(caches.get(".metadata", {})),
        "nvm": nvm,
        "autres_reseaux": home_ids[1:],
    }


def _collect_live(cfg, local_raw: Path, store: str, ssh, log):
    """Interroge Zwave-JS-UI authentifié : identités réelles, groupes, statistiques.

    Le cache du store suffit à documenter le réseau, mais l'API donne les noms
    fabricant/produit, l'état des nœuds, les groupes d'association nommés et la
    qualité radio. Son absence n'est donc pas bloquante.
    """
    if not (cfg.get("zwave_js_ui.username") and cfg.get("zwave_js_ui.password")):
        log("API Zwave-JS-UI non interrogée : aucun identifiant dans la configuration")
        return None, False
    politique = cfg.get("zwave_js_ui.nvm_backup", True)
    age_max = int(cfg.get("zwave_js_ui.nvm_max_age_days", 7) or 7)
    declenchee = False
    try:
        with ZwaveJsUiApi(cfg.get("zwave_js_ui.url"),
                          cfg.get("zwave_js_ui.username"),
                          cfg.get("zwave_js_ui.password")) as api:
            state = api.state()
            log(f"API Zwave-JS-UI : {len(state.get('nodes') or [])} nœuds, "
                f"contrôleur « {(state.get('info') or {}).get('cntStatus')} »")
            if politique:
                age = _age_derniere_nvm(ssh, store)
                doit = politique == "always" or age is None or age > age_max
                if doit:
                    log("déclenchement d'une sauvegarde NVM "
                        f"(dernière : {age if age is not None else 'aucune'} jour(s), "
                        f"seuil {age_max}) — radio indisponible quelques secondes")
                    reponse = api.backup_nvm()
                    if reponse.get("success"):
                        declenchee = True
                        log(f"sauvegarde NVM créée : "
                            f"{(reponse.get('result') or {}).get('fileName') or 'fichier déposé'}")
                    else:
                        log(f"⚠ sauvegarde NVM refusée : {reponse.get('message')}")
                else:
                    log(f"sauvegarde NVM récente ({age} jour(s)) : pas de nouveau déclenchement")
            return state, declenchee
    except ZwaveApiError as exc:
        log(f"⚠ API Zwave-JS-UI indisponible ({exc}) — repli sur le cache du store")
        return None, False


def _age_derniere_nvm(ssh, store: str):
    entries = [name for name, is_dir, _ in ssh.list_dir(f"{store}/backups/nvm")
               if not is_dir and name.lower().endswith((".bin", ".nvm"))]
    stamps = [s for s in (_stamp_from_name(n) for n in sorted(entries)) if s]
    if not stamps:
        return None
    return (datetime.now() - max(stamps)).days


def _read_json(ssh, path: str):
    content = ssh.read_text(path)
    if not content:
        return None
    try:
        return json.loads(content)
    except ValueError:
        return None


def _home_ids_from_store(ssh, store: str) -> list[str]:
    """Repli : déduit le homeId du nom des fichiers de cache les plus récents."""
    listing = ssh.run(
        f"ls -t {store}/*.jsonl 2>/dev/null | grep -vE '\\.(values|metadata)\\.jsonl$'"
    ).out
    ids = []
    for line in listing.splitlines():
        stem = Path(line.strip()).name.replace(".jsonl", "")
        if stem:
            ids.append("0x" + stem)
    return ids


def _replay(path: Path) -> dict:
    """Rejoue un journal clé/valeur : dernière écriture gagnante, `v` absent = suppression."""
    state: dict = {}
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            key = entry.get("k")
            if key is None:
                continue
            if "v" in entry:
                state[key] = entry["v"]
            else:
                state.pop(key, None)
    return state


def _by_node(store: dict) -> dict:
    """Regroupe les valeurs (clé = identifiant de valeur JSON) par nœud."""
    grouped: dict[str, list] = {}
    for key, value in store.items():
        if not isinstance(key, str) or not key.startswith("{"):
            continue
        try:
            value_id = json.loads(key)
        except ValueError:
            continue
        node = str(value_id.get("nodeId"))
        grouped.setdefault(node, []).append({"id": value_id, "valeur": value})
    return grouped


def _collect_nvm(ssh, store: str, local_raw: Path, log, cfg=None) -> dict:
    """Rapatrie **toutes** les sauvegardes NVM et qualifie la plus récente.

    Elles pèsent quelques dizaines de kilo-octets : les conserver toutes coûte
    peu et garde une trace des contrôleurs précédents (une image de taille
    différente correspond à une autre génération de clé).
    """
    directory = f"{store}/backups/nvm"
    entries = [
        (name, size) for name, is_dir, size in ssh.list_dir(directory)
        if not is_dir and name.lower().endswith((".bin", ".nvm"))
    ]
    if not entries:
        return {"disponible": False, "dossier": directory, "sauvegardes": []}
    entries.sort(key=lambda item: item[0])

    # Validation : lecture seule, jamais d'accès au contrôleur (voir exporter/nvm.py)
    politique = str((cfg.get("zwave_js_ui.nvm_validate", "auto") if cfg else "auto")).lower()
    outil = None
    if politique != "false":
        outil = nvm_outil.trouver_outil(
            ssh, cfg.get("jeedom.install_path", "/var/www/html") if cfg else "/var/www/html")
        if outil:
            log(f"validation des images NVM par @zwave-js/nvmedit (lecture seule)")
        elif politique == "true":
            log("⚠ @zwave-js/nvmedit introuvable : validation limitée à la signature")

    sauvegardes = []
    for name, size in entries:
        local = local_raw / "nvm" / name
        ssh.download(f"{directory}/{name}", local)
        stamp = _stamp_from_name(name)
        entree = {
            "fichier": name,
            "octets": size,
            "date": stamp.isoformat(timespec="seconds") if stamp else None,
            "age_jours": (datetime.now() - stamp).days if stamp else None,
            "signature": nvm_outil.signature_locale(local),
        }
        if outil:
            analyse = nvm_outil.valider(ssh, outil, f"{directory}/{name}", log=log)
            entree["analyse"] = {k: v for k, v in analyse.items() if k != "json"}
            if analyse.get("analysee"):
                # La table des nœuds et leurs voisins : le maillage, sans secret.
                (local.parent / f"{name}.json").write_text(
                    json.dumps(analyse["json"], indent=1, ensure_ascii=False),
                    encoding="utf-8")
                log(f"  {name} : {analyse['format']}, réseau {analyse['home_id']}, "
                    f"{analyse['noeuds']} nœuds")
        sauvegardes.append(entree)
    log(f"{len(sauvegardes)} sauvegarde(s) NVM rapatriée(s) "
        f"({sum(s['octets'] for s in sauvegardes) // 1024} Ko)")
    recente = sauvegardes[-1]
    age = recente.get("age_jours")
    if age is not None and age > 30:
        log(f"⚠ dernière sauvegarde NVM vieille de {age} jours "
            f"({recente['fichier']}) — déclenche-en une nouvelle")
    return {"disponible": True, "dossier": directory, "fichier": recente["fichier"],
            "octets": recente["octets"], "date": recente["date"], "age_jours": age,
            "sauvegardes": sauvegardes, "validees": bool(outil),
            "toutes": [s["fichier"] for s in sauvegardes]}


def _stamp_from_name(name: str):
    match = re.search(r"(\d{8})(\d{6})", name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
#  Structuration
# --------------------------------------------------------------------------- #
def _nodes(raw: dict) -> dict:
    """Reconstitue les nœuds : attributs, endpoints et classes de commande."""
    nodes: dict[str, dict] = {}
    for key, value in raw["cache"].items():
        match = NODE_KEY.match(str(key))
        if not match:
            continue
        node_id, attribute = match.group(1), match.group(2)
        node = nodes.setdefault(node_id, {"id": int(node_id), "attributs": {},
                                          "endpoints": {}, "securite": {}})
        endpoint_match = ENDPOINT_KEY.match(str(key))
        if endpoint_match:
            _, endpoint, command_class = endpoint_match.groups()
            node["endpoints"].setdefault(endpoint, {})[command_class] = value
        elif attribute.startswith("securityClasses."):
            node["securite"][attribute.split(".", 1)[1]] = value
        else:
            node["attributs"][attribute] = value

    live_nodes = {str(n.get("id")): n for n in ((raw.get("live") or {}).get("nodes") or [])}
    for node_id in live_nodes:
        nodes.setdefault(node_id, {"id": int(node_id), "attributs": {},
                                   "endpoints": {}, "securite": {}})

    for node_id, node in nodes.items():
        node["live"] = live_nodes.get(node_id) or {}
        node["nom"] = node["live"].get("name") or (
            (raw["noms"].get(node_id) or {}).get("name")
            if isinstance(raw["noms"].get(node_id), dict) else raw["noms"].get(node_id))
        valeurs = raw["valeurs"].get(node_id) or []
        metadonnees = {_value_key(m["id"]): m["valeur"] for m in
                       (raw["metadonnees"].get(node_id) or [])}
        # Les valeurs de l'API portent libellé, description et bornes : elles
        # remplacent celles reconstituées depuis le cache quand elles existent.
        node["parametres"] = (_parametres_live(node["live"])
                              or _parametres(valeurs, metadonnees))
        node["associations"] = _associations(valeurs)
        node["groupes"] = node["live"].get("groups") or []
        node["versions"] = _properties(valeurs, 134)
        firmwares = node["versions"].get("firmwareVersions")
        if isinstance(firmwares, list):
            node["versions"]["firmwareVersions"] = list(dict.fromkeys(firmwares))
        node["identification"] = _properties(valeurs, 114)
        node["mesures"] = _mesures_live(node["live"]) or _mesures(valeurs, metadonnees)
    return dict(sorted(nodes.items(), key=lambda kv: int(kv[0])))


def _valeurs_live(live: dict) -> list[dict]:
    valeurs = live.get("values")
    if isinstance(valeurs, dict):
        return [v for v in valeurs.values() if isinstance(v, dict)]
    return [v for v in (valeurs or []) if isinstance(v, dict)]


def _parametres_live(live: dict) -> list[dict]:
    """Paramètres de configuration tels que l'API les expose (CC 112)."""
    out = []
    for value in _valeurs_live(live):
        if value.get("commandClass") != 112 or not isinstance(value.get("property"), int):
            continue
        etats = {}
        for state in value.get("states") or []:
            if isinstance(state, dict):
                etats[str(state.get("value"))] = state.get("text")
        out.append({
            "parametre": value.get("property"),
            "bit": value.get("propertyKey"),
            "libelle": value.get("propertyName") or value.get("label"),
            "valeur": value.get("value"),
            "valeur_libelle": etats.get(str(value.get("value"))),
            "defaut": value.get("default"),
            "min": value.get("min"),
            "max": value.get("max"),
            "taille": value.get("valueSize"),
            "unite": value.get("unit"),
            "modifiable": value.get("writeable"),
            "etats": etats,
            "description": value.get("description"),
        })
    return sorted(out, key=lambda p: (p["parametre"], str(p.get("bit"))))


def _mesures_live(live: dict) -> list[dict]:
    ignored = {112, 133, 142, 134, 114}
    out = []
    for value in _valeurs_live(live):
        if value.get("commandClass") in ignored:
            continue
        out.append({
            "classe": value.get("commandClassName")
                      or COMMAND_CLASSES.get(value.get("commandClass"), "?"),
            "endpoint": value.get("endpoint"),
            "propriete": value.get("propertyName") or value.get("property"),
            "cle": value.get("propertyKey"),
            "libelle": value.get("label"),
            "valeur": value.get("value"),
            "unite": value.get("unit"),
        })
    return sorted(out, key=lambda m: (str(m["classe"]), str(m["endpoint"]),
                                      str(m["propriete"])))


def _value_key(value_id: dict) -> str:
    return (f"{value_id.get('commandClass')}:{value_id.get('endpoint')}:"
            f"{value_id.get('property')}:{value_id.get('propertyKey')}")


def _properties(valeurs: list, command_class: int) -> dict:
    return {
        str(v["id"].get("property")): v["valeur"]
        for v in valeurs if v["id"].get("commandClass") == command_class
        and not isinstance(v["id"].get("property"), int)
    }


def _parametres(valeurs: list, metadonnees: dict) -> list[dict]:
    """Paramètres de configuration du module (classe de commande 112)."""
    out = []
    for value in valeurs:
        value_id = value["id"]
        if value_id.get("commandClass") != 112:
            continue
        parameter = value_id.get("property")
        if not isinstance(parameter, int):
            continue  # 'isParamInformationFromConfig' & co.
        meta = metadonnees.get(_value_key(value_id)) or {}
        states = meta.get("states") or {}
        out.append({
            "parametre": parameter,
            "bit": value_id.get("propertyKey"),
            "libelle": meta.get("label"),
            "valeur": value["valeur"],
            "valeur_libelle": states.get(str(value["valeur"])),
            "defaut": meta.get("default"),
            "min": meta.get("min"),
            "max": meta.get("max"),
            "taille": meta.get("valueSize"),
            "unite": meta.get("unit"),
            "modifiable": meta.get("writeable"),
            "etats": states,
            "description": meta.get("description"),
        })
    return sorted(out, key=lambda p: (p["parametre"], str(p.get("bit"))))


def _associations(valeurs: list) -> list[dict]:
    """Groupes d'association (classes 133 et 142)."""
    groupes: dict[tuple, dict] = {}
    for value in valeurs:
        value_id = value["id"]
        command_class = value_id.get("commandClass")
        if command_class not in (133, 142):
            continue
        property_name = value_id.get("property")
        group = value_id.get("propertyKey")
        if property_name == "groupCount":
            continue
        if group is None:
            continue
        entry = groupes.setdefault(
            (command_class, group),
            {"classe": COMMAND_CLASSES.get(command_class, command_class),
             "groupe": group, "cibles": None, "max": None},
        )
        if property_name == "nodeIds":
            entry["cibles"] = value["valeur"]
        elif property_name == "maxNodes":
            entry["max"] = value["valeur"]
        elif property_name == "endpoints":
            entry["endpoints"] = value["valeur"]
    return [g for _, g in sorted(groupes.items(), key=lambda kv: (kv[0][0], kv[0][1]))]


def _mesures(valeurs: list, metadonnees: dict) -> list[dict]:
    """Valeurs courantes hors configuration/association/versions."""
    ignored = {112, 133, 142, 134, 114}
    out = []
    for value in valeurs:
        value_id = value["id"]
        command_class = value_id.get("commandClass")
        if command_class in ignored:
            continue
        meta = metadonnees.get(_value_key(value_id)) or {}
        if value_id.get("property") == "interviewComplete":
            continue
        out.append({
            "classe": COMMAND_CLASSES.get(command_class, f"0x{command_class:02x}"
                                          if isinstance(command_class, int) else command_class),
            "endpoint": value_id.get("endpoint"),
            "propriete": value_id.get("property"),
            "cle": value_id.get("propertyKey"),
            "libelle": meta.get("label"),
            "valeur": value["valeur"],
            "unite": meta.get("unit"),
        })
    return sorted(out, key=lambda m: (str(m["classe"]), str(m["endpoint"]),
                                      str(m["propriete"])))


# --------------------------------------------------------------------------- #
#  Rendu
# --------------------------------------------------------------------------- #
def render(run, raw: dict) -> dict:
    nodes = _nodes(raw)
    settings = raw["settings"]
    for section, values in settings.items():
        if isinstance(values, dict):
            for key, value in values.items():
                if any(marker in key for marker in SECRET_SETTINGS):
                    run.redactor.add_secret(f"zwave_js_ui.settings.{section}.{key}", value)

    run.write_json(f"{DIR}/raw/settings.json", settings)
    run.write_json(f"{DIR}/raw/nodes-names.json", raw["noms"])
    if raw.get("utilisateurs"):
        run.write_json(f"{DIR}/raw/users.json", raw["utilisateurs"])

    fiches = {}
    for node_id, node in nodes.items():
        fiches[node_id] = f"noeuds/{slug(str(node_id) + '-' + str(node.get('nom') or 'noeud'))}.md"

    controller_id = _controller_id(nodes)
    if controller_id in nodes and not nodes[controller_id].get("nom"):
        nodes[controller_id]["nom"] = "Contrôleur"
        fiches[controller_id] = f"noeuds/{controller_id}-controleur.md"
    for node_id, node in nodes.items():
        _render_node(run, node, fiches[node_id], node_id == controller_id)

    run.write_text(f"{DIR}/README.md", _render_index(raw, nodes, fiches, controller_id))

    run.data["zwave"] = {
        "par_node": {node_id: {
            "name": node.get("nom"),
            "fiche": f"{DIR}/{fiches[node_id]}",
            "fabricant": node["live"].get("manufacturer"),
            "produit": node["live"].get("productLabel"),
            "description": node["live"].get("productDescription"),
            "firmware": node["live"].get("firmwareVersion"),
            "statut": node["live"].get("statut") or node["live"].get("status"),
            "securite": node["live"].get("security") or _security_label(node),
            "db_link": node["live"].get("dbLink"),
            "parametres": node["parametres"],
            "associations": node["associations"],
            "groupes": node.get("groupes") or [],
        } for node_id, node in nodes.items()},
        "fiches": {node_id: f"{DIR}/{path}" for node_id, path in fiches.items()},
    }
    parametres = sum(len(n["parametres"]) for n in nodes.values())
    return {"noeuds": len(nodes), "parametres": parametres,
            "nvm": raw["nvm"].get("fichier") or "absente",
            "nvm_age_jours": raw["nvm"].get("age_jours")}


def _controller_id(nodes: dict) -> str:
    for node_id, node in nodes.items():
        if node.get("live", {}).get("isControllerNode"):
            return node_id
    for node_id, node in nodes.items():
        if (node["attributs"].get("nodeType") or "").lower().startswith("controller"):
            return node_id
    return next(iter(nodes), "")


def _render_index(raw: dict, nodes: dict, fiches: dict, controller_id: str) -> str:
    settings = raw["settings"] or {}
    zwave = settings.get("zwave") or {}
    controller = nodes.get(controller_id, {})
    nvm = raw["nvm"]

    out = [front_matter({"type": "zwave-reseau", "home_id": raw["home_id"],
                         "noeuds": len(nodes)})]
    out.append("# Réseau Z-Wave (Zwave-JS-UI)\n\n")
    out.append(
        "Données lues dans le store de Zwave-JS-UI : topologie, sécurité et "
        "paramètres réellement écrits dans les modules.\n"
    )

    info = (raw.get("live") or {}).get("info") or {}
    live_ctrl = controller.get("live") or {}
    out.append(heading(2, "Contrôleur et clé USB"))
    out.append(definition_list([
        ("Home ID", raw["home_id"]),
        ("Nœud contrôleur", f"{controller_id} — {controller.get('nom') or NA}"),
        ("Matériel", " ".join(str(x) for x in (live_ctrl.get("manufacturer"),
                                               live_ctrl.get("productLabel"),
                                               live_ctrl.get("productDescription")) if x)
         or None),
        ("État", info.get("cntStatus") or live_ctrl.get("status")),
        ("Version SDK / Z-Wave", f"{info.get('appVersion')} / {info.get('zwaveVersion')}"
         if info else None),
        ("Version zwave-js-server", info.get("serverVersion")),
        ("Port série", zwave.get("port")),
        ("Firmware", live_ctrl.get("firmwareVersion")
         or ", ".join(controller.get("versions", {}).get("firmwareVersions") or [])
         or controller.get("versions", {}).get("firmwareVersion")),
        ("Version protocole", controller.get("versions", {}).get("protocolVersion")),
        ("Soft reset activé", zwave.get("enableSoftReset")),
        ("Serveur Z-Wave JS", zwave.get("serverEnabled")),
        ("Clés de sécurité S0/S2", "définies (valeurs dans le fichier de secrets)"
         if zwave.get("securityKeys") else "aucune"),
        ("Clés Long Range", "définies" if zwave.get("securityKeysLongRange") else "aucune"),
        ("Passerelle MQTT", (settings.get("mqtt") or {}).get("host")),
        ("Store", raw["store"]),
    ]))
    if raw.get("autres_reseaux"):
        out.append(
            f"\n> Caches d'anciens réseaux également présents dans le store : "
            f"{', '.join(raw['autres_reseaux'])}. Ils ne sont pas exportés.\n"
        )

    out.append(heading(2, "Sauvegarde NVM du contrôleur"))
    if nvm.get("disponible"):
        out.append(definition_list([
            ("Sauvegarde la plus récente", nvm.get("fichier")),
            ("Date", nvm.get("date")),
            ("Ancienneté", f"{nvm.get('age_jours')} jour(s)"
             if nvm.get("age_jours") is not None else NA),
            ("Taille", f"{nvm.get('octets')} octets"),
            ("Créée par cet export", nvm.get("declenchee_par_export")),
            ("Emplacement dans l'export", f"`{DIR}/raw/nvm/`"),
            ("Source sur le serveur", nvm.get("dossier")),
        ]))
        out.append(heading(3, f"Sauvegardes rapatriées ({len(nvm.get('sauvegardes') or [])})"))
        home_courant = raw.get("home_id")
        rangs = []
        for sauvegarde in reversed(nvm.get("sauvegardes") or []):
            analyse = sauvegarde.get("analyse") or {}
            signature = sauvegarde.get("signature") or {}
            rangs.append([
                sauvegarde["fichier"], sauvegarde["date"], sauvegarde["age_jours"],
                sauvegarde["octets"],
                analyse.get("format") or signature.get("format_suppose"),
                analyse.get("home_id") or NA,
                analyse.get("noeuds") if analyse.get("analysee") else NA,
                nvm_outil.verdict(analyse, signature, home_courant),
            ])
        out.append(table(
            ["Fichier", "Date", "Âge (j)", "Octets", "Format", "Réseau", "Nœuds",
             "Verdict"], rangs))
        if nvm.get("validees"):
            out.append(
                "\n> Chaque image a été **analysée par la bibliothèque officielle de "
                "zwave-js** (`@zwave-js/nvmedit`), qui l'a convertie en JSON : le "
                "nombre de nœuds annoncé est celui réellement contenu dans l'image, "
                "pas une déduction faite sur sa taille. L'opération lit un fichier et "
                "n'accède jamais au contrôleur. Le JSON obtenu accompagne chaque "
                "image dans `raw/nvm/` : il porte la configuration du contrôleur et la "
                "table des nœuds avec leurs voisins et leurs routes, et ne contient "
                "aucune clé de chiffrement.\n"
            )
        formats = {(s.get("analyse") or {}).get("format")
                   or (s.get("signature") or {}).get("format_suppose")
                   for s in nvm.get("sauvegardes") or []}
        if len(formats) > 1:
            out.append(
                "\n> Plusieurs formats coexistent, signe d'un changement de "
                "contrôleur : une image ne se restaure que sur une clé de la même "
                "génération. Le verdict ci-dessus indique laquelle est utilisable "
                "telle quelle. `nvmedit` sait convertir un dump 500 series en 700 "
                "series (commande `500to700`) si la plus ancienne devait servir.\n"
            )
        out.append(heading(3, "Restaurer une NVM"))
        out.append(
            "1. Insérer la clé de remplacement (même génération : ici 700/800 series).\n"
            "2. Dans Zwave-JS-UI : *Settings → Backup / Restore → Restore NVM*, "
            "puis choisir le fichier depuis `" + DIR + "/raw/nvm/`.\n"
            "3. Redémarrer le démon du plugin zwavejs depuis Jeedom.\n"
            "4. Vérifier que les nœuds remontent (`Alive`) et relancer un export.\n\n"
            "La restauration réécrit le `home ID`, les clés de chiffrement et la "
            "table des nœuds : les modules retrouvent le réseau sans réappairage, "
            "et les identifiants Jeedom (`logicalId` = node ID) restent valides.\n"
        )
        if (nvm.get("age_jours") or 0) > 30:
            out.append(
                f"\n> ⚠ Cette sauvegarde a {nvm['age_jours']} jours. En cas de "
                "remplacement de la clé, les nœuds appairés depuis cette date "
                "seraient perdus. Déclenche une nouvelle sauvegarde NVM depuis "
                "Zwave-JS-UI (Settings → Backup / Restore) avant de t'y fier.\n"
            )
    else:
        out.append(
            "_Aucune sauvegarde NVM trouvée._ Sans elle, le remplacement de la clé "
            "USB impose de réappairer tous les modules. À créer depuis Zwave-JS-UI.\n"
        )

    out.append(heading(2, "La NVM suffit-elle ?"))
    out.append(
        "Non, pas à elle seule — mais c'est la pièce irremplaçable.\n\n"
    )
    out.append(table(
        ["Élément", "Contenu dans la NVM ?", "Où le retrouver sinon"],
        [
            ["Home ID, table des nœuds, routes", "oui",
             "nulle part : sans NVM, il faut réappairer"],
            ["Clés réseau S0/S2", "oui",
             "`settings.json` (masqué, valeurs dans le fichier de secrets) et la "
             "configuration du plugin Jeedom"],
            ["Associations gérées par le contrôleur", "oui",
             "tableaux « Associations » des fiches de nœuds"],
            ["Paramètres de configuration des modules", "non — ils vivent dans "
             "chaque module et survivent au changement de clé",
             "tableaux « Paramètres de configuration » des fiches de nœuds"],
            ["Noms et emplacements des nœuds", "non",
             "`nodes.json` et les fiches de nœuds"],
            ["Réglages de Zwave-JS-UI (passerelle MQTT, journaux, port série)", "non",
             "`settings.json`"],
            ["Cache des valeurs et métadonnées", "non",
             "`*.jsonl` du store"],
            ["Rattachement aux équipements Jeedom", "non",
             "dump SQL + fiches `02-equipements` (le `logicalId` Jeedom est le node ID)"],
        ],
    ))
    out.append(
        "\nAutrement dit : restaurer la NVM sur une clé de même génération "
        "ramène le réseau ; restaurer en plus `settings.json`, `nodes.json` et la "
        "base Jeedom ramène l'installation. Si c'est un **module** qui meurt et non "
        "la clé, la NVM ne sert à rien : ce sont les tableaux de paramètres des "
        "fiches de nœuds qui permettent de configurer le remplaçant à l'identique.\n"
    )

    out.append(heading(2, f"Nœuds ({len(nodes)})"))
    rows = []
    for node_id, node in nodes.items():
        attributs = node["attributs"]
        identification = node["identification"]
        live = node.get("live") or {}
        rows.append([
            node_id,
            f"[{node.get('nom') or 'sans nom'}]({fiches[node_id]})",
            live.get("manufacturer") or _hex(identification.get("manufacturerId")),
            live.get("productLabel") or _hex(identification.get("productId")),
            live.get("productDescription"),
            live.get("firmwareVersion")
            or ", ".join(node["versions"].get("firmwareVersions") or []) or NA,
            live.get("security") or _security_label(node),
            live.get("status") or attributs.get("nodeType"),
            len(node["parametres"]),
            len(node["associations"]) or len(node.get("groupes") or []),
            _date(live.get("lastActive") or attributs.get("lastSeen")),
        ])
    out.append(table(
        ["Node", "Nom", "Fabricant", "Produit", "Description", "Firmware", "Sécurité",
         "État", "Paramètres", "Groupes", "Vu le"], rows,
    ))

    out.append(heading(2, "Synthèse"))
    interviews = {}
    for node in nodes.values():
        stage = node["attributs"].get("interviewStage") or "?"
        interviews[stage] = interviews.get(stage, 0) + 1
    out.append(table(["Étape d'interview", "Nœuds"],
                     [[k, v] for k, v in sorted(interviews.items())]))
    return "".join(out)


def _render_node(run, node: dict, fiche: str, is_controller: bool) -> None:
    attributs = node["attributs"]
    identification = node["identification"]
    versions = node["versions"]
    name = node.get("nom") or f"Nœud {node['id']}"

    out = [front_matter({
        "type": "zwave-controleur" if is_controller else "zwave-noeud",
        "node_id": node["id"],
        "nom": name,
        "protocole": "z-wave",
        "firmware": ", ".join(versions.get("firmwareVersions") or []),
    })]
    out.append(f"# Nœud {node['id']} — {name}\n\n")
    if is_controller:
        out.append("_Contrôleur du réseau (clé USB)._\n")

    live = node.get("live") or {}
    out.append(heading(2, "Identification"))
    device_class = attributs.get("deviceClass") or (live.get("endpoints") or [{}])[0].get("deviceClass") or {}
    out.append(definition_list([
        ("Node ID", node["id"]),
        ("Fabricant", live.get("manufacturer")),
        ("Produit", live.get("productLabel")),
        ("Description", live.get("productDescription")),
        ("Emplacement (Zwave-JS-UI)", live.get("loc")),
        ("Référence base de données", live.get("dbLink")),
        ("Fichier de configuration", (live.get("deviceConfig") or {}).get("filename")),
        ("Fabricant (ID)", _hex(identification.get("manufacturerId") or live.get("manufacturerId"))),
        ("Type de produit", _hex(identification.get("productType") or live.get("productType"))),
        ("Identifiant produit", _hex(identification.get("productId") or live.get("productId"))),
        ("Firmware", live.get("firmwareVersion")
         or ", ".join(versions.get("firmwareVersions") or []) or NA),
        ("Mise à jour possible",
         (live.get("firmwareCapabilities") or {}).get("firmwareUpgradable")),
        ("Version du protocole", versions.get("protocolVersion")
         or attributs.get("protocolVersion")),
        ("Type de bibliothèque", versions.get("libraryType")),
        ("Classe d'appareil", f"basic={device_class.get('basic')}, "
                              f"generic={device_class.get('generic')} "
                              f"({GENERIC_DEVICE_CLASSES.get(device_class.get('generic'), '?')}), "
                              f"specific={device_class.get('specific')}"),
        ("Étape d'interview", live.get("interviewStage") or attributs.get("interviewStage")),
        ("Vu pour la dernière fois",
         _date(live.get("lastActive") or attributs.get("lastSeen"))),
    ]))

    statistiques = live.get("statistics") or {}
    if live or statistiques:
        out.append(heading(2, "État et qualité radio"))
        lwr = statistiques.get("lwr") or {}
        out.append(definition_list([
            ("État", live.get("status")),
            ("Prêt", live.get("ready")),
            ("En échec", live.get("failed")),
            ("Temps de réponse moyen (RTT)",
             f"{statistiques['rtt']} ms" if statistiques.get("rtt") is not None else None),
            ("Puissance reçue (RSSI)",
             f"{statistiques['rssi']} dBm" if statistiques.get("rssi") is not None else None),
            ("Trames émises / reçues",
             f"{statistiques.get('commandsTX')} / {statistiques.get('commandsRX')}"
             if statistiques else None),
            ("Trames perdues (TX / RX)",
             f"{statistiques.get('commandsDroppedTX')} / "
             f"{statistiques.get('commandsDroppedRX')}" if statistiques else None),
            ("Route utilisée (répéteurs)",
             ", ".join(str(r) for r in lwr.get("repeaters") or []) or "liaison directe"
             if lwr else None),
            ("Voisins", ", ".join(str(n) for n in live.get("neighbors") or []) or None),
            ("Maintenu éveillé", live.get("keepAwake")),
        ]))

    out.append(heading(2, "Réseau et alimentation"))
    out.append(definition_list([
        ("Type de nœud", attributs.get("nodeType")),
        ("À l'écoute (alimenté)", attributs.get("isListening")),
        ("Écoute fréquente (FLiRS)", attributs.get("isFrequentListening")),
        ("Routeur", attributs.get("isRouting")),
        ("Beaming", attributs.get("supportsBeaming")),
        ("Débits supportés", attributs.get("supportedDataRates")),
        ("Route de retour vers le SUC", attributs.get("hasSUCReturnRoute")),
        ("Bootstrappé", attributs.get("bootstrapped")),
    ]))

    out.append(heading(2, "Sécurité"))
    out.append(definition_list(
        [("Supporte le chiffrement", attributs.get("supportsSecurity")),
         ("Classe active", _security_label(node))]
        + [(classe, valeur) for classe, valeur in sorted(node["securite"].items())]
    ))

    parametres = node["parametres"]
    out.append(heading(2, f"Paramètres de configuration ({len(parametres)})"))
    if parametres:
        out.append(
            "Valeurs réellement présentes dans le module. Ce tableau suffit à "
            "reconfigurer un module de remplacement à l'identique.\n\n"
        )
        out.append(table(
            ["N°", "Libellé", "Valeur", "Signification", "Défaut", "Plage", "Unité",
             "Modifiable", "Description"],
            [[p["parametre"], p["libelle"], p["valeur"], p["valeur_libelle"],
              p["defaut"], f"{p['min']} … {p['max']}" if p["min"] is not None else NA,
              p.get("unite"), p["modifiable"], p.get("description")]
             for p in parametres],
        ))
        detailed = [p for p in parametres if p["etats"]]
        if detailed:
            out.append(heading(3, "Valeurs possibles"))
            for parameter in detailed:
                states = ", ".join(f"`{k}` = {v}" for k, v in parameter["etats"].items())
                out.append(f"- **{parameter['parametre']}** "
                           f"{parameter['libelle'] or ''} : {states}\n")
    else:
        out.append("_Aucun paramètre en cache (module sans configuration ou non interrogé)._\n")

    groupes = node.get("groupes") or []
    if groupes:
        out.append(heading(2, f"Groupes d'association ({len(groupes)})"))
        out.append(table(
            ["Groupe", "Intitulé", "Endpoint", "Maximum", "Lifeline", "Multi-canal"],
            [[g.get("value"), g.get("title"), g.get("endpoint"), g.get("maxNodes"),
              g.get("isLifeline"), g.get("multiChannel")] for g in groupes],
        ))

    associations = node["associations"]
    out.append(heading(2, f"Associations ({len(associations)})"))
    if associations:
        out.append(table(
            ["Classe", "Groupe", "Nœuds cibles", "Endpoints", "Maximum"],
            [[a["classe"], a["groupe"], a.get("cibles"), a.get("endpoints"), a.get("max")]
             for a in associations],
        ))
    else:
        out.append("_Aucune association._\n")

    endpoints = node["endpoints"]
    if endpoints:
        out.append(heading(2, "Endpoints et classes de commande"))
        rows = []
        for endpoint, classes in sorted(endpoints.items(), key=lambda kv: int(kv[0])):
            for command_class, info in sorted(classes.items(), key=lambda kv: int(kv[0])):
                cc_id = int(command_class)
                info = info if isinstance(info, dict) else {}
                rows.append([
                    endpoint, f"0x{cc_id:02x}",
                    COMMAND_CLASSES.get(cc_id, "?"), info.get("version"),
                    info.get("isSupported"), info.get("isControlled"),
                    info.get("secure"),
                ])
        out.append(table(
            ["Endpoint", "Classe", "Nom", "Version", "Supportée", "Contrôlée", "Sécurisée"],
            rows,
        ))

    mesures = node["mesures"]
    if mesures:
        out.append(heading(2, f"Valeurs courantes ({len(mesures)})"))
        out.append(table(
            ["Classe", "Endpoint", "Propriété", "Libellé", "Valeur", "Unité"],
            [[m["classe"], m["endpoint"],
              f"{m['propriete']}" + (f"[{m['cle']}]" if m["cle"] is not None else ""),
              m["libelle"], m["valeur"], m["unite"]] for m in mesures],
        ))

    run.write_text(f"{DIR}/{fiche}", "".join(out))
    run.write_json(f"{DIR}/raw/noeuds/{node['id']}.json", node)


def _security_label(node: dict) -> str:
    actives = [classe for classe, valeur in (node["securite"] or {}).items() if valeur]
    return ", ".join(sorted(actives)) if actives else "aucune (non sécurisé)"


def _hex(value) -> str:
    if isinstance(value, int):
        return f"0x{value:04x} ({value})"
    return NA if value in (None, "") else str(value)


def _date(timestamp) -> str:
    if not isinstance(timestamp, (int, float)):
        return NA
    try:
        return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).astimezone().strftime(
            "%Y-%m-%d %H:%M"
        )
    except (OverflowError, OSError, ValueError):
        return NA
