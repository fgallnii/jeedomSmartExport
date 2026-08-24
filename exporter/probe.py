"""Découverte de la topologie : ce qui existe, où, et avec quels accès.

`probe` ne modifie rien. Il produit un rapport JSON et un résumé lisible qui
servent à renseigner les champs [AUTO] de config.yaml et à cadrer l'export.
"""
from __future__ import annotations

import json
import platform
import re
import shlex
import sys
from pathlib import Path

import yaml

from .jeedom_api import JeedomApi
from .mqtt_client import MqttCollector, MqttError
from .sql import read_db_config
from .plugin_apis import Zigbee2Mqtt, ZwaveJsUi
from .local import Local, est_local
from .ssh import Ssh, SshError

# Méthodes JSON-RPC testées : la disponibilité varie selon la version de Jeedom.
API_METHODS = [
    ("ping", {}),
    ("version", {}),
    ("datetime", {}),
    ("summary::global", {}),
    ("jeeObject::all", {}),
    ("object::all", {}),
    ("eqLogic::all", {}),
    ("cmd::all", {}),
    ("scenario::all", {}),
    ("plugin::listPlugin", {}),
    ("user::all", {}),
    ("update::all", {}),
    ("message::all", {}),
]

CONTAINER_HINTS = {
    "zwave_js_ui": ("zwave-js-ui", "zwavejs2mqtt", "zwavejs"),
    "zigbee2mqtt": ("zigbee2mqtt", "z2m"),
    "mqtt": ("mosquitto", "mqtt"),
    "jeedom": ("jeedom",),
}

DB_KEYS = ("host", "port", "dbname", "username", "password")

# Les services sont embarqués dans les plugins Jeedom (pas de Docker par défaut) :
# on cherche leurs dossiers de données aux emplacements connus.
PLUGIN_PATHS = {
    "zwave_js_ui": {
        "plugins": ("zwavejs", "zwave", "zwavejs2mqtt"),
        "candidates": ("data", "data/store", "resources/zwave-js-ui/store", "store"),
        "files": ("settings.json", "nodes.json", "scenes.json", "store.json"),
        "patterns": ("*.jsonl", "*.bin", "*.nvm"),
    },
    "zigbee2mqtt": {
        "plugins": ("z2m", "zigbee2mqtt", "zigbee"),
        "candidates": ("data", "resources/zigbee2mqtt/data", "data/data"),
        "files": ("configuration.yaml", "database.db", "coordinator_backup.json",
                  "devices.yaml", "groups.yaml", "state.json", "secret.yaml"),
        "patterns": (),
    },
}


def run(cfg, output_dir: Path) -> dict:
    report = {
        "local": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        "jeedom_http": {},
        "jeedom_ssh": {},
        "zwave_js_ui": {},
        "zigbee2mqtt": {},
        "suggestions": {},
        "warnings": [],
    }

    _probe_jeedom_api(cfg, report)
    _probe_plugins_http(cfg, report)
    _probe_mqtt(cfg, report)
    if cfg.get("ssh.enabled", True):
        _probe_ssh(cfg, report)
    else:
        report["warnings"].append("ssh.enabled=false : pas de dump SQL ni d'archive filesystem")

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "probe-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    suggested = output_dir / "suggested-config.yaml"
    suggested.write_text(
        "# Valeurs détectées par `probe` — à recopier dans config.yaml\n"
        + yaml.safe_dump(report["suggestions"], allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return report


# --------------------------------------------------------------------------- #
#  API Jeedom
# --------------------------------------------------------------------------- #
def _probe_jeedom_api(cfg, report: dict) -> None:
    url = cfg.get("jeedom.url")
    key = cfg.get("jeedom.api_key")
    section = report["jeedom_http"]
    section["url"] = url
    if not url:
        report["warnings"].append("jeedom.url non renseigné")
        return
    if not key:
        report["warnings"].append(
            "jeedom.api_key vide : l'API JSON-RPC ne peut pas être testée "
            "(Réglages > Système > Configuration > API)"
        )
        return

    api = JeedomApi(url, key, verify_tls=cfg.get("jeedom.verify_tls", True))
    methods = {}
    for method, params in API_METHODS:
        ok, result = api.try_call(method, params)
        entry = {"ok": ok}
        if ok:
            entry["shape"] = _shape(result)
        else:
            entry["error"] = result[:180]
        methods[method] = entry
    section["methods"] = methods
    section["api_reachable"] = any(entry["ok"] for entry in methods.values())

    if methods.get("version", {}).get("ok"):
        ok, version = api.try_call("version")
        if ok:
            section["version"] = version
            report["suggestions"].setdefault("jeedom", {})["version"] = version

    counts = {}
    for label, method in (("objets", "jeeObject::all"), ("objets_legacy", "object::all"),
                          ("equipements", "eqLogic::all"), ("commandes", "cmd::all"),
                          ("scenarios", "scenario::all"), ("plugins", "plugin::listPlugin")):
        entry = methods.get(method, {})
        shape = entry.get("shape", "")
        match = re.match(r"list\[(\d+)\]", str(shape))
        if entry.get("ok") and match:
            counts[label] = int(match.group(1))
    section["counts"] = counts


def _shape(value):
    if isinstance(value, list):
        sample = value[0] if value else None
        keys = sorted(sample.keys())[:20] if isinstance(sample, dict) else None
        return f"list[{len(value)}]" + (f" keys={keys}" if keys else "")
    if isinstance(value, dict):
        return f"dict keys={sorted(value.keys())[:20]}"
    return f"{type(value).__name__}={str(value)[:60]}"


# --------------------------------------------------------------------------- #
#  APIs plugins
# --------------------------------------------------------------------------- #
def _probe_plugins_http(cfg, report: dict) -> None:
    if cfg.get("zwave_js_ui.enabled", True) and cfg.get("zwave_js_ui.url"):
        client = ZwaveJsUi(
            cfg.get("zwave_js_ui.url"),
            username=cfg.get("zwave_js_ui.username", ""),
            password=cfg.get("zwave_js_ui.password", ""),
        )
        report["zwave_js_ui"]["http"] = client.probe()
    if cfg.get("zigbee2mqtt.enabled", True) and cfg.get("zigbee2mqtt.url"):
        client = Zigbee2Mqtt(
            cfg.get("zigbee2mqtt.url"), auth_token=cfg.get("zigbee2mqtt.auth_token", "")
        )
        report["zigbee2mqtt"]["http"] = client.probe()


# --------------------------------------------------------------------------- #
#  Serveur (SSH)
# --------------------------------------------------------------------------- #
def _probe_ssh(cfg, report: dict) -> None:
    section = report["jeedom_ssh"]
    local = est_local(cfg)
    section["mode"] = "local" if local else "distant"
    try:
        ssh = Local(cfg) if local else Ssh(cfg)
        ssh.connect()
    except SshError as exc:
        section["error"] = str(exc)
        report["warnings"].append(f"SSH indisponible : {exc}")
        return

    with ssh:
        section["whoami"] = ssh.run("id -un").out
        section["is_root"] = section["whoami"] == "root"
        section["sudo_without_password"] = ssh.run("sudo -n true").ok
        section["uname"] = ssh.run("uname -a").out
        section["os"] = ssh.run(
            "cat /etc/os-release 2>/dev/null | grep -E '^(PRETTY_NAME|VERSION_ID)='"
        ).out
        section["arch"] = ssh.run("uname -m").out
        section["binaries"] = {
            name: ssh.which(name)
            for name in ("mysqldump", "mysql", "mariadb-dump", "tar", "gzip",
                         "docker", "php", "systemctl", "rsync")
        }
        section["disk_free"] = ssh.run("df -h / /var 2>/dev/null | tail -n +1").out
        section["uptime"] = ssh.run("uptime").out

        _probe_jeedom_install(ssh, cfg, section, report)
        _probe_docker(ssh, report, section)
        _probe_plugin_data(ssh, cfg, report)
        _probe_serial_devices(ssh, section)
        _probe_database(ssh, cfg, section, report)


def _probe_jeedom_install(ssh: Ssh, cfg, section: dict, report: dict) -> None:
    path = cfg.get("jeedom.install_path", "/var/www/html")
    install = {"path": path, "exists": ssh.exists(path)}
    if not install["exists"]:
        found = ssh.run(
            "ls -d /var/www/html /var/www/jeedom /opt/jeedom /usr/share/jeedom 2>/dev/null"
        ).out
        install["candidates"] = found.splitlines()
        report["warnings"].append(
            f"{path} absent sur le serveur. Candidats : {install['candidates'] or 'aucun'}"
        )
    else:
        install["core_config_readable"] = ssh.exists(f"{path}/core/config/common.config.php")
        install["size"] = ssh.run(f"du -sh {shlex.quote(path)} 2>/dev/null").out
        install["backup_dir"] = ssh.run(
            f"ls -lh {shlex.quote(path)}/backup 2>/dev/null | tail -5"
        ).out
        install["plugins"] = sorted(
            name for name, is_dir, _ in ssh.list_dir(f"{path}/plugins") if is_dir
        )
        install["core_version"] = ssh.run(
            f"grep -m1 -oE \"'[0-9]+\\.[0-9]+\\.[0-9]+'\" {shlex.quote(path)}/core/config/version 2>/dev/null "
            f"|| cat {shlex.quote(path)}/core/config/version 2>/dev/null"
        ).out
    section["install"] = install


def _probe_docker(ssh: Ssh, report: dict, section: dict) -> None:
    if not section["binaries"].get("docker"):
        section["docker"] = {"available": False}
        return
    listing = ssh.run(
        "docker ps -a --format '{{.Names}}\\t{{.Image}}\\t{{.Status}}'", sudo=True
    )
    containers = []
    for line in listing.out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            containers.append({"name": parts[0], "image": parts[1], "status": parts[2]})
    docker = {"available": True, "containers": containers}
    section["docker"] = docker
    if not containers:
        return

    for key, hints in CONTAINER_HINTS.items():
        match = next(
            (c for c in containers
             if any(h in c["name"].lower() or h in c["image"].lower() for h in hints)),
            None,
        )
        if not match:
            continue
        mounts_raw = ssh.run(
            f"docker inspect {shlex.quote(match['name'])} "
            "--format '{{range .Mounts}}{{.Source}}|{{.Destination}}|{{.Type}}{{\"\\n\"}}{{end}}'",
            sudo=True,
        ).out
        mounts = [dict(zip(("source", "destination", "type"), line.split("|")))
                  for line in mounts_raw.splitlines() if "|" in line]
        devices = ssh.run(
            f"docker inspect {shlex.quote(match['name'])} "
            "--format '{{range .HostConfig.Devices}}{{.PathOnHost}}{{\"\\n\"}}{{end}}'",
            sudo=True,
        ).out.splitlines()
        info = {"container": match["name"], "image": match["image"],
                "status": match["status"], "mounts": mounts, "devices": devices}
        target = report.setdefault(key, {})
        target["docker"] = info

        host_path = _pick_mount(key, mounts)
        if host_path:
            info["host_path"] = host_path
            info["content"] = [name for name, _, _ in ssh.list_dir(host_path)][:40]
            suggestion = report["suggestions"].setdefault(key, {})
            suggestion["docker_container"] = match["name"]
            suggestion["store_path" if key == "zwave_js_ui" else "data_path"] = host_path


def _pick_mount(key: str, mounts: list[dict]) -> str | None:
    wanted = {"zwave_js_ui": ("/usr/src/app/store", "/store"),
              "zigbee2mqtt": ("/app/data", "/data"),
              "mqtt": ("/mosquitto",)}.get(key, ())
    for mount in mounts:
        if mount.get("destination") in wanted:
            return mount.get("source")
    return mounts[0].get("source") if mounts else None


def _probe_serial_devices(ssh: Ssh, section: dict) -> None:
    """Identifie les clés USB Z-Wave / Zigbee (modèle, chemin stable)."""
    section["serial"] = {
        "by_id": ssh.run("ls -l /dev/serial/by-id/ 2>/dev/null").out,
        "tty": ssh.run("ls -l /dev/tty{USB,ACM}* 2>/dev/null").out,
        "usb": ssh.run("lsusb 2>/dev/null").out,
    }


def _probe_database(ssh: Ssh, cfg, section: dict, report: dict) -> None:
    creds = {key: cfg.get(f"database.{key if key != 'dbname' else 'name'}") for key in DB_KEYS}
    source = "config.yaml"
    path = cfg.get("jeedom.install_path", "/var/www/html")
    if not (creds["username"] and creds["password"] and creds["dbname"]):
        parsed = _read_db_config(ssh, path)
        if parsed:
            source = parsed.pop("_source")
            creds = {**creds, **{k: v for k, v in parsed.items() if v}}
        else:
            report["warnings"].append(
                "identifiants MySQL introuvables : renseigne la section `database` "
                "de config.yaml, ou vérifie l'accès à "
                f"{path}/core/config/common.config.php"
            )

    db = {"source": source, "host": creds.get("host"), "port": creds.get("port"),
          "name": creds.get("dbname"), "user": creds.get("username"),
          "password_found": bool(creds.get("password"))}
    section["database"] = db
    client = section["binaries"].get("mysql")
    if not (client and creds.get("username") and creds.get("dbname")):
        return

    defaults = (
        f"[client]\\nhost={creds.get('host') or 'localhost'}\\n"
        f"port={creds.get('port') or 3306}\\nuser={creds['username']}\\n"
        f"password=\"{creds.get('password', '')}\"\\n"
    )
    query = (
        "SELECT table_name, table_rows, "
        "ROUND((data_length+index_length)/1024/1024,1) AS mb "
        "FROM information_schema.tables WHERE table_schema=DATABASE() "
        "ORDER BY (data_length+index_length) DESC;"
    )
    cmd = (
        f"umask 077; f=$(mktemp); printf '{defaults}' > $f; "
        f"{client} --defaults-extra-file=$f {shlex.quote(creds['dbname'])} "
        f"-B -e {shlex.quote(query)}; rc=$?; rm -f $f; exit $rc"
    )
    result = ssh.run(cmd, sudo=True)
    if not result.ok:
        db["error"] = (result.err or result.out)[:300]
        report["warnings"].append("connexion MySQL en échec — vérifie les identifiants")
        return
    tables = []
    for line in result.out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3:
            tables.append({"table": parts[0], "rows": parts[1], "size_mb": parts[2]})
    db["tables"] = tables
    db["total_mb"] = round(sum(float(t["size_mb"] or 0) for t in tables), 1)
    db["history_mb"] = round(
        sum(float(t["size_mb"] or 0) for t in tables
            if t["table"] in cfg.get("database.history_tables", [])), 1
    )


def _read_db_config(ssh: Ssh, install_path: str) -> dict:
    """Lit les identifiants MySQL de Jeedom.

    On demande d'abord à PHP d'évaluer common.config.php : c'est insensible au
    format du fichier, qui a changé entre les versions de Jeedom. Repli sur une
    analyse textuelle si PHP n'est pas exploitable.
    """
    config_file = f"{install_path}/core/config/common.config.php"
    data = read_db_config(ssh, install_path)
    if data:
        return {**{k: data.get(k) for k in DB_KEYS}, "_source": "php eval"}

    content = ssh.read_text(config_file)
    if not content:
        return {}
    parsed = _parse_common_config(content)
    return {**parsed, "_source": "common.config.php"} if parsed else {}


def _parse_common_config(content: str) -> dict:
    """Extrait les identifiants MySQL de core/config/common.config.php."""
    out = {}
    patterns = (
        # $CONFIG['db']['username'] = 'valeur';
        r"""\[\s*['"]db['"]\s*\]\s*\[\s*['"]{key}['"]\s*\]\s*=\s*['"]([^'"]*)['"]""",
        # 'db' => array( 'username' => 'valeur', … )
        r"""['"]{key}['"]\s*=>\s*['"]([^'"]*)['"]""",
    )
    for key in DB_KEYS:
        for pattern in patterns:
            match = re.search(pattern.format(key=key), content)
            if match:
                out[key] = match.group(1)
                break
    return out


# --------------------------------------------------------------------------- #
#  MQTT
# --------------------------------------------------------------------------- #
def _probe_mqtt(cfg, report: dict) -> None:
    """Le broker est le canal de collecte de Zigbee2MQTT : on vérifie l'accès."""
    from urllib.parse import urlparse

    host = cfg.get("mqtt.host") or urlparse(cfg.get("zigbee2mqtt.url", "") or "").hostname
    if not host:
        return
    section = {"host": host, "port": cfg.get("mqtt.port", 1883)}
    report["mqtt"] = section
    collector = MqttCollector(host, cfg.get("mqtt.port", 1883),
                              cfg.get("mqtt.username", ""), cfg.get("mqtt.password", ""),
                              client_id="jeedomsmartexport-probe")
    try:
        messages = collector.collect(["#"], settle=2.0, timeout=15)
    except MqttError as exc:
        section["accessible"] = False
        section["erreur"] = str(exc)
        report["warnings"].append(f"MQTT : {exc}")
        return
    section["accessible"] = True
    section["anonyme"] = not bool(cfg.get("mqtt.username"))
    roots: dict[str, int] = {}
    for topic in messages:
        root = topic.split("/")[0]
        roots[root] = roots.get(root, 0) + 1
    section["arborescences"] = dict(sorted(roots.items(), key=lambda kv: -kv[1]))
    base = cfg.get("zigbee2mqtt.base_topic", "zigbee2mqtt")
    section["z2m_bridge_present"] = f"{base}/bridge/info" in messages
    if not section["z2m_bridge_present"]:
        report["warnings"].append(
            f"aucun topic {base}/bridge/info retenu : vérifie zigbee2mqtt.base_topic"
        )
    if section["anonyme"]:
        report["warnings"].append(
            "le broker MQTT accepte les connexions anonymes depuis le réseau — "
            "pratique pour l'export, à revoir côté sécurité"
        )


# --------------------------------------------------------------------------- #
#  Dossiers de données des plugins (cas embarqué, sans Docker)
# --------------------------------------------------------------------------- #
def _probe_plugin_data(ssh: Ssh, cfg, report: dict) -> None:
    install = cfg.get("jeedom.install_path", "/var/www/html")
    for key, spec in PLUGIN_PATHS.items():
        found = {}
        for plugin in spec["plugins"]:
            root = f"{install}/plugins/{plugin}"
            if not ssh.exists(root):
                continue
            found["plugin"] = plugin
            found["plugin_path"] = root
            for candidate in spec["candidates"]:
                path = f"{root}/{candidate}"
                names = [name for name, _, _ in ssh.list_dir(path)]
                if not names:
                    continue
                interesting = sorted(set(names) & set(spec["files"]))
                if interesting or not found.get("data_path"):
                    found.setdefault("data_path", path)
                if interesting:
                    found["data_path"] = path
                    found["fichiers_cles"] = interesting
                    found["contenu"] = sorted(names)[:40]
                    break
            if spec["patterns"] and found.get("data_path"):
                matches = ssh.run(
                    "find " + shlex.quote(found["data_path"]) + " -maxdepth 2 \\( "
                    + " -o ".join(f"-name {shlex.quote(p)}" for p in spec["patterns"])
                    + " \\) -printf '%p\\t%s\\n' 2>/dev/null | head -20"
                ).out
                found["fichiers_binaires"] = [
                    dict(zip(("chemin", "octets"), line.split("\t")))
                    for line in matches.splitlines() if "\t" in line
                ]
            break
        if not found:
            report["warnings"].append(
                f"{key} : aucun dossier de données trouvé sous {install}/plugins/"
                f"({', '.join(spec['plugins'])})"
            )
            continue
        target = report.setdefault(key, {})
        target["fichiers"] = found
        suggestion = report["suggestions"].setdefault(key, {})
        suggestion["store_path" if key == "zwave_js_ui" else "data_path"] = found.get("data_path")
