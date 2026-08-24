"""Export Zigbee2MQTT : collecte via MQTT puis génération Markdown.

Z2M publie tout son état en topics retenus. On y trouve la configuration réelle
du réseau (canal, panId, coordinateur) et de chaque équipement : constructeur,
modèle, endpoints, clusters, bindings, reportings et capacités (`exposes`).
La clé réseau n'y figure pas : elle est récupérée par l'étape filesystem
(`configuration.yaml`), via SSH.
"""
from __future__ import annotations

import json

from .markdown import definition_list, front_matter, heading, slug, table
from .mqtt_client import MqttCollector, MqttError

DIR = "07-zigbee"
DEFAULT_DATA = "plugins/z2m/data"
# Fichiers du plugin indispensables à un reprovisionnement : la clé réseau et le
# backup du coordinateur ne sont pas publiés en MQTT.
DATA_FILES = ("configuration.yaml", "coordinator_backup.json", "database.db",
              "state.json", "devices.yaml", "groups.yaml", "secret.yaml",
              "configuration_backup_v1.yaml", "configuration_backup_v2.yaml",
              "configuration_backup_v3.yaml", "configuration_backup_v4.yaml",
              "configuration_backup_v5.yaml")


# --------------------------------------------------------------------------- #
#  Collecte
# --------------------------------------------------------------------------- #
def collect(cfg) -> dict:
    base = cfg.get("zigbee2mqtt.base_topic", "zigbee2mqtt")
    host = cfg.get("mqtt.host") or _host_from_url(cfg.get("zigbee2mqtt.url", ""))
    if not host:
        raise MqttError("aucun hôte MQTT : renseigne mqtt.host dans config.yaml")
    collector = MqttCollector(
        host,
        cfg.get("mqtt.port", 1883),
        cfg.get("mqtt.username", ""),
        cfg.get("mqtt.password", ""),
        client_id="jeedomsmartexport-zigbee",
    )
    messages = collector.collect([f"{base}/#"], settle=2.5, timeout=30)

    bridge, states = {}, {}
    for topic, payload in messages.items():
        suffix = topic[len(base) + 1:] if topic.startswith(base + "/") else topic
        if suffix.endswith(("/set", "/get")):
            continue
        parsed = _parse(payload)
        if suffix.startswith("bridge/"):
            bridge[suffix[len("bridge/"):]] = parsed
        else:
            states[suffix] = parsed
    return {"base_topic": base, "host": host, "bridge": bridge, "states": states}


def _parse(payload: bytes):
    text = payload.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


def _host_from_url(url: str) -> str:
    from urllib.parse import urlparse

    return urlparse(url).hostname or ""


# --------------------------------------------------------------------------- #
#  Rendu
# --------------------------------------------------------------------------- #
def render(run, raw: dict) -> dict:
    bridge = raw.get("bridge", {})
    info = bridge.get("info") or {}
    devices = [d for d in (bridge.get("devices") or []) if isinstance(d, dict)]
    coordinator = next((d for d in devices if d.get("type") == "Coordinator"), None)
    nodes = [d for d in devices if d.get("type") != "Coordinator"]
    groups = bridge.get("groups") or []
    states = raw.get("states", {})
    options = ((info.get("config") or {}).get("devices") or {})

    # Données brutes : source de vérité pour un reprovisionnement.
    # `definitions` (catalogue complet des équipements supportés par Z2M, ~350 ko)
    # n'est pas propre à l'installation : on ne le conserve pas.
    for name, payload in bridge.items():
        if name in ("definitions", "converters", "extensions"):
            continue
        run.write_json(f"{DIR}/raw/bridge-{slug(name)}.json", payload)
    run.write_json(f"{DIR}/raw/etats-retenus.json", states)

    for device in nodes:
        _render_device(run, device, states, options)

    run.write_text(f"{DIR}/README.md", _render_index(raw, info, coordinator, nodes, groups))

    # Partagé avec l'étape équipements Jeedom pour le croisement par IEEE / nom.
    run.data.setdefault("zigbee", {})["par_ieee"] = {
        d.get("ieee_address"): d for d in nodes if d.get("ieee_address")
    }
    run.data["zigbee"]["par_nom"] = {
        d.get("friendly_name"): d for d in nodes if d.get("friendly_name")
    }
    run.data["zigbee"]["options"] = options
    return {"equipements": len(nodes), "groupes": len(groups),
            "coordinateur": (info.get("coordinator") or {}).get("type"),
            "version_z2m": info.get("version")}


def _render_index(raw, info, coordinator, nodes, groups) -> str:
    network = info.get("network") or {}
    coord_info = info.get("coordinator") or {}
    config = info.get("config") or {}
    serial = config.get("serial") or {}
    advanced = config.get("advanced") or {}

    out = [front_matter({
        "type": "zigbee-reseau",
        "version_z2m": info.get("version"),
        "coordinateur": coord_info.get("type"),
        "canal": network.get("channel"),
        "equipements": len(nodes),
    })]
    out.append("# Réseau Zigbee (Zigbee2MQTT)\n")
    out.append(
        "\nConfiguration réelle du réseau Zigbee, lue sur les topics MQTT retenus "
        f"`{raw.get('base_topic')}/bridge/*`.\n"
    )

    out.append(heading(2, "Coordinateur"))
    out.append(definition_list([
        ("Type", coord_info.get("type")),
        ("Adresse IEEE", coord_info.get("ieee_address")),
        ("Révision firmware", (coord_info.get("meta") or {}).get("revision")),
        ("Version firmware", _firmware(coord_info.get("meta") or {})),
        ("Adaptateur", serial.get("adapter")),
        ("Port série", serial.get("port")),
        ("Débit", serial.get("baudrate")),
        ("Version Zigbee2MQTT", f"{info.get('version')} (commit {info.get('commit')})"),
    ]))
    out.append(
        "\n> Le port série est référencé par `/dev/serial/by-id/…` : ce chemin reste "
        "stable au remplacement de la clé uniquement si le modèle est identique. "
        "Après changement de clé, restaurer `coordinator_backup.json` "
        "(voir `08-…`/`09-filesystem`) pour conserver le réseau et les appairages.\n"
    )

    out.append(heading(2, "Paramètres réseau"))
    out.append(definition_list([
        ("Canal", network.get("channel")),
        ("PAN ID", network.get("pan_id")),
        ("Extended PAN ID", network.get("extended_pan_id")),
        ("Clé réseau", "voir fichier de secrets / configuration.yaml (non exposée en MQTT)"),
        ("Appairage ouvert", info.get("permit_join")),
        ("Disponibilité (availability)", (config.get("availability") or {}).get("enabled")),
        ("Journalisation", f"niveau={advanced.get('log_level')}, "
                           f"dossier={advanced.get('log_directory')}"),
        ("Cache d'état", advanced.get("cache_state")),
        ("Broker MQTT", (config.get("mqtt") or {}).get("server")),
        ("Topic de base", (config.get("mqtt") or {}).get("base_topic")),
        ("Frontend", f"{(config.get('frontend') or {}).get('package')} "
                     f"port {(config.get('frontend') or {}).get('port')}"),
    ]))

    out.append(heading(2, f"Équipements ({len(nodes)})"))
    rows = []
    for device in sorted(nodes, key=lambda d: str(d.get("friendly_name") or "")):
        definition = device.get("definition") or {}
        rows.append([
            f"[{device.get('friendly_name')}](peripheriques/{slug(device.get('friendly_name'))}.md)",
            definition.get("vendor") or device.get("manufacturer"),
            definition.get("model") or device.get("model_id"),
            device.get("type"),
            device.get("power_source"),
            device.get("ieee_address"),
            "oui" if device.get("supported") else "non",
        ])
    out.append(table(
        ["Nom", "Marque", "Modèle", "Rôle", "Alimentation", "IEEE", "Supporté"], rows
    ))

    if groups:
        out.append(heading(2, f"Groupes ({len(groups)})"))
        out.append(table(
            ["ID", "Nom", "Membres"],
            [[g.get("id"), g.get("friendly_name"),
              ", ".join(str(m.get("ieee_address")) for m in (g.get("members") or []))]
             for g in groups],
        ))

    out.append(heading(2, "Répartition"))
    out.append(table(
        ["Critère", "Valeur", "Nombre"],
        _distribution(nodes),
    ))
    return "".join(out)


def _distribution(nodes) -> list[list]:
    rows = []
    for label, getter in (
        ("Marque", lambda d: (d.get("definition") or {}).get("vendor")),
        ("Rôle", lambda d: d.get("type")),
        ("Alimentation", lambda d: d.get("power_source")),
    ):
        counts: dict[str, int] = {}
        for device in nodes:
            counts[str(getter(device) or "inconnu")] = counts.get(str(getter(device) or "inconnu"), 0) + 1
        for value, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            rows.append([label, value, count])
    return rows


def _firmware(meta: dict) -> str:
    parts = [meta.get("majorrel"), meta.get("minorrel"), meta.get("maintrel")]
    if all(p is not None for p in parts):
        return ".".join(str(p) for p in parts)
    return ""


def _render_device(run, device: dict, states: dict, options: dict) -> None:
    name = device.get("friendly_name") or device.get("ieee_address")
    definition = device.get("definition") or {}
    ieee = device.get("ieee_address")
    state = states.get(name) if isinstance(states.get(name), dict) else {}

    out = [front_matter({
        "type": "zigbee-equipement",
        "nom": name,
        "ieee": ieee,
        "marque": definition.get("vendor") or device.get("manufacturer"),
        "modele": definition.get("model") or device.get("model_id"),
        "protocole": "zigbee",
    })]
    out.append(f"# {name}\n")
    if definition.get("description"):
        out.append(f"\n_{definition['description']}_\n")

    out.append(heading(2, "Identité matérielle"))
    out.append(definition_list([
        ("Marque", definition.get("vendor")),
        ("Modèle", definition.get("model")),
        ("Fabricant déclaré", device.get("manufacturer")),
        ("Référence constructeur", device.get("model_id")),
        ("Adresse IEEE", ieee),
        ("Adresse réseau", device.get("network_address")),
        ("Rôle Zigbee", device.get("type")),
        ("Alimentation", device.get("power_source")),
        ("Date code", device.get("date_code")),
        ("Firmware", device.get("software_build_id")),
        ("Mise à jour OTA", definition.get("supports_ota")),
        ("Supporté par Z2M", device.get("supported")),
        ("Source du convertisseur", definition.get("source")),
        ("Interview", device.get("interview_state") or device.get("interview_completed")),
        ("Désactivé", device.get("disabled")),
    ]))

    exposes = _flatten_exposes(definition.get("exposes") or [])
    out.append(heading(2, f"Capacités exposées ({len(exposes)})"))
    out.append(table(
        ["Propriété", "Libellé", "Type", "Accès", "Unité", "Valeurs / bornes", "Catégorie"],
        [[e["property"], e["label"], e["type"], _access(e.get("access")), e.get("unit"),
          e.get("domain"), e.get("category")] for e in exposes],
    ))
    out.append(
        "\nAccès : `L` lecture (publié), `E` écriture (`/set`), `D` interrogeable (`/get`).\n"
    )

    endpoints = device.get("endpoints") or {}
    if endpoints:
        out.append(heading(2, "Endpoints et clusters"))
        rows = []
        for endpoint_id, endpoint in endpoints.items():
            clusters = endpoint.get("clusters") or {}
            rows.append([
                endpoint_id,
                clusters.get("input"),
                clusters.get("output"),
                len(endpoint.get("bindings") or []),
                len(endpoint.get("configured_reportings") or []),
                len(endpoint.get("scenes") or []),
            ])
        out.append(table(
            ["Endpoint", "Clusters entrants", "Clusters sortants", "Bindings",
             "Reportings", "Scènes"], rows
        ))
        bindings = [(eid, b) for eid, ep in endpoints.items()
                    for b in (ep.get("bindings") or [])]
        if bindings:
            out.append(heading(3, "Bindings (liaisons directes)"))
            out.append(table(
                ["Endpoint", "Cluster", "Cible", "Type"],
                [[eid, b.get("cluster"),
                  (b.get("target") or {}).get("ieee_address")
                  or (b.get("target") or {}).get("id"),
                  (b.get("target") or {}).get("type")] for eid, b in bindings],
            ))
        reportings = [(eid, r) for eid, ep in endpoints.items()
                      for r in (ep.get("configured_reportings") or [])]
        if reportings:
            out.append(heading(3, "Reportings configurés"))
            out.append(table(
                ["Endpoint", "Cluster", "Attribut", "Min", "Max", "Delta"],
                [[eid, r.get("cluster"), r.get("attribute"),
                  r.get("minimum_report_interval"), r.get("maximum_report_interval"),
                  r.get("reportable_change")] for eid, r in reportings],
            ))

    device_options = options.get(ieee) or {}
    out.append(heading(2, "Options Zigbee2MQTT configurées"))
    if device_options:
        out.append(table(["Option", "Valeur"],
                         [[k, v] for k, v in sorted(device_options.items())]))
    else:
        out.append("_Aucune option spécifique : comportement par défaut du convertisseur._\n")

    disponibles = definition.get("options") or []
    out.append(heading(2, f"Options réglables ({len(disponibles)})"))
    if disponibles:
        out.append(
            "Options acceptées par le convertisseur Z2M pour cet équipement, à "
            "placer sous `devices: <ieee>:` dans `configuration.yaml`. La colonne "
            "« Configurée » indique la valeur actuellement en place.\n\n"
        )
        out.append(table(
            ["Option", "Type", "Libellé", "Configurée", "Bornes / valeurs", "Description"],
            [[o.get("property"), o.get("type"), o.get("label"),
              device_options.get(o.get("property")), _domain(o), o.get("description")]
             for o in disponibles if isinstance(o, dict)],
        ))
    else:
        out.append("_Le convertisseur n'expose aucune option pour cet équipement._\n")

    if state:
        out.append(heading(2, "Dernier état connu"))
        out.append(table(["Propriété", "Valeur"],
                         [[k, v] for k, v in sorted(state.items())
                          if not isinstance(v, (dict, list))]))

    run.write_text(f"{DIR}/peripheriques/{slug(name)}.md", "".join(out))
    run.write_json(f"{DIR}/raw/equipements/{slug(name)}.json", device)


def _flatten_exposes(exposes: list, prefix: str = "") -> list[dict]:
    """Aplatit les capacités, y compris les types composites (`features`)."""
    out = []
    for expose in exposes:
        if not isinstance(expose, dict):
            continue
        features = expose.get("features")
        name = expose.get("property") or expose.get("name") or expose.get("type")
        if features:
            label = expose.get("label") or expose.get("type")
            out.extend(_flatten_exposes(features, f"{prefix}{label}."))
            continue
        out.append({
            "property": f"{prefix}{name}",
            "label": expose.get("label") or name,
            "type": expose.get("type"),
            "access": expose.get("access"),
            "unit": expose.get("unit"),
            "category": expose.get("category"),
            "domain": _domain(expose),
        })
    return out


def _domain(expose: dict) -> str:
    if expose.get("values"):
        return ", ".join(str(v) for v in expose["values"])
    bounds = []
    if expose.get("value_min") is not None:
        bounds.append(f"min {expose['value_min']}")
    if expose.get("value_max") is not None:
        bounds.append(f"max {expose['value_max']}")
    if expose.get("value_step") is not None:
        bounds.append(f"pas {expose['value_step']}")
    if expose.get("value_on") is not None or expose.get("value_off") is not None:
        bounds.append(f"on={expose.get('value_on')} / off={expose.get('value_off')}")
    return ", ".join(bounds)


def _access(access) -> str:
    if not isinstance(access, int):
        return ""
    return "".join(letter for bit, letter in ((1, "L"), (2, "E"), (4, "D")) if access & bit)


# --------------------------------------------------------------------------- #
#  Fichiers du plugin (via SSH)
# --------------------------------------------------------------------------- #
def collect_files(cfg, ssh, local_dir, log=print) -> dict:
    """Rapatrie les fichiers de données de Zigbee2MQTT et isole la clé réseau."""
    import re
    from pathlib import Path

    data_path = cfg.get("zigbee2mqtt.data_path") or (
        cfg.get("jeedom.install_path", "/var/www/html").rstrip("/") + "/" + DEFAULT_DATA
    )
    if not ssh.exists(data_path):
        raise FileNotFoundError(
            f"dossier de données Zigbee2MQTT introuvable : {data_path} "
            "(renseigne zigbee2mqtt.data_path)"
        )
    local_dir = Path(local_dir)
    recuperes, network_key, converters = [], None, []
    for name in DATA_FILES:
        remote = f"{data_path}/{name}"
        if not ssh.exists(remote):
            continue
        ssh.download(remote, local_dir / name)
        recuperes.append(name)
        if name == "configuration.yaml":
            content = ssh.read_text(remote) or ""
            match = re.search(r"network_key:\s*(\[[^\]]*\]|\S+)", content)
            if match:
                network_key = match.group(1).strip()
            # Un convertisseur externe modifie le comportement d'un équipement :
            # sans son fichier, l'installation n'est pas reproductible.
            for chemin in re.findall(r"^\s*-\s*(\S+\.(?:js|ts))\s*$",
                                     content.split("external_converters:")[-1][:2000],
                                     re.MULTILINE):
                if ssh.exists(chemin):
                    ssh.download(chemin, local_dir.parent / "converters"
                                 / chemin.split("/")[-1])
                    converters.append(chemin)

    backup = _lire_backup_coordinateur(local_dir / "coordinator_backup.json")
    log(f"fichiers Zigbee2MQTT récupérés : {', '.join(recuperes) or 'aucun'}"
        + (f" — {len(converters)} convertisseur(s) externe(s)" if converters else ""))
    return {"data_path": data_path, "fichiers": recuperes,
            "network_key": network_key,
            "convertisseurs": converters,
            "backup": backup,
            "coordinator_backup": "coordinator_backup.json" in recuperes}


def _lire_backup_coordinateur(chemin) -> dict:
    """Qualifie le backup du coordinateur : date, réseau, périphériques inclus."""
    from pathlib import Path as _Path

    chemin = _Path(chemin)
    if not chemin.is_file():
        return {"present": False}
    try:
        data = json.loads(chemin.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return {"present": True, "lisible": False}
    meta = data.get("metadata") or {}
    return {
        "present": True,
        "lisible": True,
        "format": meta.get("format"),
        "source": meta.get("source"),
        "date": (meta.get("internal") or {}).get("date"),
        "coordinateur": data.get("coordinator_ieee"),
        "pan_id": data.get("pan_id"),
        "extended_pan_id": data.get("extended_pan_id"),
        "canal": data.get("channel"),
        "cle_reseau": bool((data.get("network_key") or {}).get("key")),
        "compteur_trames": (data.get("network_key") or {}).get("frame_counter"),
        "peripheriques": len(data.get("devices") or []),
        "octets": chemin.stat().st_size,
    }


def render_files(run, info: dict) -> None:
    """Sauvegarde de la clé Zigbee : ce qui est récupéré et comment s'en servir."""
    if info.get("network_key"):
        run.redactor.add_secret("zigbee2mqtt.network_key", info["network_key"])
    backup = info.get("backup") or {}
    out = [front_matter({"type": "zigbee-sauvegarde-cle",
                         "coordinator_backup": bool(backup.get("present")),
                         "peripheriques_dans_backup": backup.get("peripheriques")})]
    out.append("# Sauvegarde de la clé Zigbee\n\n")
    out.append(
        "Contrairement au Z-Wave, il n'y a pas de dump binaire de la mémoire du "
        "coordinateur : l'identité du réseau Zigbee tient dans trois fichiers, tous "
        f"copiés depuis `{info['data_path']}` vers `{DIR}/raw/store/`.\n"
    )

    out.append(heading(2, "Sauvegarde du coordinateur"))
    if backup.get("present") and backup.get("lisible"):
        out.append(definition_list([
            ("Fichier", f"`{DIR}/raw/store/coordinator_backup.json`"),
            ("Format", f"{backup.get('format')} v{backup.get('source')}"),
            ("Écrit le", backup.get("date")),
            ("Coordinateur (IEEE)", backup.get("coordinateur")),
            ("PAN ID", backup.get("pan_id")),
            ("Extended PAN ID", backup.get("extended_pan_id")),
            ("Canal", backup.get("canal")),
            ("Clé réseau incluse", backup.get("cle_reseau")),
            ("Compteur de trames", backup.get("compteur_trames")),
            ("Périphériques listés", backup.get("peripheriques")),
            ("Taille", f"{backup.get('octets')} octets"),
        ]))
        if not backup.get("peripheriques"):
            out.append(
                "\n> **La table des périphériques est vide dans ce backup** "
                "(`devices: 0`). C'est le comportement de l'adaptateur deconz "
                "(ConBee) avec zigbee-herdsman : seule l'identité réseau est "
                "sauvegardée, pas les clés de liaison par équipement. "
                "Conséquence pratique : après restauration sur une clé neuve, les "
                "équipements rejoignent le réseau parce que le PAN ID, le canal et "
                "la clé réseau sont identiques, et Zigbee2MQTT retrouve leur "
                "définition dans `database.db`. En revanche, un équipement appairé "
                "avec une clé de liaison unique (install code) devra être "
                "réappairé.\n"
            )
        out.append(
            "\n> Ce fichier est réécrit par Zigbee2MQTT à chaque démarrage de "
            "l'adaptateur : sa date reflète le dernier redémarrage du démon, pas "
            "celle de l'export. Le compteur de trames sauvegardé étant figé, une "
            "restauration ancienne peut provoquer des rejets de trames le temps "
            "que les compteurs se resynchronisent.\n"
        )
    else:
        out.append(
            "_Aucun `coordinator_backup.json` exploitable._ Sans lui, le "
            "remplacement de la clé impose de reconstituer le réseau à la main "
            "(même PAN ID, même canal, même clé réseau depuis `configuration.yaml`) "
            "ou de réappairer tous les équipements.\n"
        )

    out.append(heading(2, "Fichiers récupérés"))
    out.append(table(
        ["Fichier", "Rôle"],
        [[f, _role_fichier(f)] for f in info.get("fichiers") or []],
    ))
    if info.get("convertisseurs"):
        out.append(heading(2, "Convertisseurs externes"))
        out.append(
            "Fichiers JavaScript qui modifient ou ajoutent la prise en charge "
            f"d'équipements. Copiés dans `{DIR}/raw/converters/`. Sans eux, les "
            "équipements concernés ne se comporteront pas à l'identique.\n\n"
        )
        out.append(table(["Chemin d'origine"], [[c] for c in info["convertisseurs"]]))

    out.append(heading(2, "Confidentialité de ces fichiers"))
    out.append(
        f"Les fichiers de `{DIR}/raw/store/` sont des **copies conformes**, non "
        "masquées : `configuration.yaml` et ses versions antérieures contiennent la "
        "clé réseau en clair, `coordinator_backup.json` également, et "
        "`database.db` porte les adresses de tous les équipements. C'est "
        "indispensable pour restaurer, mais cela place ce sous-dossier au même "
        "niveau de confidentialité que le fichier de secrets.\n\n"
        "Le masquage ne s'applique qu'aux fichiers produits par l'export "
        "(`.md` et `.json` de synthèse), jamais aux copies de fichiers sources.\n"
    )

    out.append(heading(2, "Remplacer une clé Zigbee morte"))
    out.append(
        "1. Brancher la nouvelle clé et relever son chemin "
        "`/dev/serial/by-id/…` (voir `00-systeme/materiel.md`).\n"
        "2. Arrêter le démon Zigbee2MQTT depuis Jeedom.\n"
        "3. Reporter `serial.port` — et `serial.adapter` si le modèle change — dans "
        "`configuration.yaml`.\n"
        "4. Restaurer `coordinator_backup.json` dans le dossier de données : au "
        "démarrage, Zigbee2MQTT réapplique PAN ID, canal et clé réseau à la clé "
        "neuve.\n"
        "5. Remettre `database.db` en place pour retrouver les équipements, leurs "
        "noms et leurs endpoints.\n"
        "6. Redémarrer, puis laisser les équipements sur pile se réveiller "
        "(jusqu'à 24 h pour certains capteurs).\n\n"
        "Un changement de famille d'adaptateur (ConBee → Sonoff/CC2652) rend la "
        "restauration incertaine : prévoir un réappairage complet, en s'appuyant "
        "sur les fiches `peripheriques/*.md` pour retrouver noms et options.\n"
    )
    run.write_text(f"{DIR}/sauvegarde-cle.md", "".join(out))


def _role_fichier(nom: str) -> str:
    if nom.startswith("configuration_backup"):
        return "version antérieure de la configuration (historique du plugin)"
    return {
        "configuration.yaml": "configuration complète : canal, PAN ID, clé réseau, "
                              "options par équipement, accès MQTT",
        "coordinator_backup.json": "identité réseau du coordinateur (clé, PAN ID, canal)",
        "database.db": "équipements appairés : adresses, endpoints, définitions",
        "state.json": "dernier état connu de chaque équipement",
        "devices.yaml": "options par équipement (si séparées de configuration.yaml)",
        "groups.yaml": "groupes Zigbee",
        "secret.yaml": "identifiants MQTT et clé réseau externalisés",
    }.get(nom, "—")
