"""Inventaire de l'hôte : matériel, système, dongles USB, services, personnalisations.

Sans ces informations, un export ne permet pas de reconstruire l'installation :
il faut savoir sur quel matériel elle tournait, quelle clé USB était branchée sur
quel port stable, quels services l'accompagnaient, et quel code personnalisé les
scénarios appellent.
"""
from __future__ import annotations

import shlex
from pathlib import Path

from .markdown import definition_list, front_matter, heading, table

DIR = "00-systeme"
PAQUETS = ("mariadb-server", "apache2", "php", "mosquitto", "nodejs", "docker-ce",
           "docker.io", "python3")


def run_stage(run) -> dict:
    ssh = run.ssh
    if ssh is None:
        raise RuntimeError("accès SSH requis")
    install = run.cfg.get("jeedom.install_path", "/var/www/html").rstrip("/")

    materiel = _collecte(ssh, install)
    run.write_text(f"{DIR}/materiel.md", _render(run, materiel))
    run.write_json(f"{DIR}/raw/materiel.json", materiel)

    php = _collecte_php(ssh, install, run)
    run.data["systeme"] = materiel
    return {"dongles": len(materiel.get("dongles") or []),
            "services": len(materiel.get("services") or []),
            "fonctions_php": php}


def _collecte(ssh, install: str) -> dict:
    def out(command: str, sudo: bool = False) -> str:
        return ssh.run(command, sudo=sudo).out.strip()

    dongles = []
    for ligne in out("ls -l /dev/serial/by-id/ 2>/dev/null").splitlines():
        if "->" not in ligne:
            continue
        gauche, cible = ligne.split("->")
        nom = gauche.split()[-1]
        dongles.append({"chemin_stable": f"/dev/serial/by-id/{nom}",
                        "peripherique": cible.strip().split("/")[-1],
                        "description": _decrire_dongle(nom)})

    services = [l.split()[0] for l in out(
        "systemctl list-units --type=service --state=running --no-legend 2>/dev/null"
    ).splitlines() if l.strip()]

    containers = []
    for ligne in out("docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}'",
                     sudo=True).splitlines():
        parts = ligne.split("\t")
        if len(parts) >= 3:
            containers.append({"nom": parts[0], "image": parts[1], "etat": parts[2]})

    paquets = {}
    for paquet in PAQUETS:
        version = out(f"dpkg-query -W -f='${{Version}}' {shlex.quote(paquet)} 2>/dev/null")
        if version:
            paquets[paquet] = version

    return {
        "hote": out("hostname"),
        "modele": out("tr -d '\\0' < /proc/device-tree/model 2>/dev/null") or out("uname -m"),
        "systeme": out("grep PRETTY_NAME /etc/os-release | cut -d= -f2 | tr -d '\"'"),
        "noyau": out("uname -r"),
        "architecture": out("uname -m"),
        "uptime": out("uptime -p"),
        "processeur": out("grep -m1 'model name' /proc/cpuinfo | cut -d: -f2").strip()
                      or out("nproc") + " cœur(s)",
        "memoire": out("free -h | awk '/Mem:/{print $2\" total, \"$3\" utilisés\"}'"),
        "disques": out("df -h / /var /tmp 2>/dev/null | awk 'NR==1 || /\\/dev\\//'"),
        "reseau": out("ip -4 -o addr show scope global | awk '{print $2\": \"$4}'"),
        "passerelle": out("ip route | awk '/default/{print $3\" via \"$5}'"),
        "fuseau": out("timedatectl show -p Timezone --value 2>/dev/null") or out("date +%Z"),
        "dongles": dongles,
        "usb": out("lsusb 2>/dev/null"),
        "services": services,
        "containers": containers,
        "paquets": paquets,
        "php": out("php -v 2>/dev/null | head -1"),
        "mariadb": out("mysql --version 2>/dev/null"),
        "install": install,
        "taille_install": out(f"du -sh {shlex.quote(install)} 2>/dev/null | cut -f1", sudo=True),
        "crontab_root": out("crontab -l 2>/dev/null | grep -vE '^#|^$'", sudo=True),
    }


def _decrire_dongle(nom: str) -> str:
    """Devine le rôle d'un dongle à partir de son identifiant USB."""
    minuscule = nom.lower()
    if "conbee" in minuscule or "dresden" in minuscule:
        return "coordinateur Zigbee (Dresden Elektronik ConBee)"
    if "cp2102" in minuscule or "silicon_labs" in minuscule:
        return "contrôleur Z-Wave (Silicon Labs 700/800 series)"
    if "zstick" in minuscule or "aeotec" in minuscule or "0658" in minuscule:
        return "contrôleur Z-Wave (Aeotec Z-Stick)"
    if "rfxcom" in minuscule:
        return "passerelle RFXCOM"
    return "rôle non identifié"


def _collecte_php(ssh, install: str, run) -> int:
    """Récupère les fonctions PHP personnalisées appelées par les scénarios."""
    dossier = f"{install}/data/php"
    fichiers = [nom for nom, is_dir, _ in ssh.list_dir(dossier) if not is_dir]
    if not fichiers:
        return 0
    for nom in fichiers:
        contenu = ssh.read_text(f"{dossier}/{nom}")
        if contenu is None:
            continue
        run.write_text(f"{DIR}/php-personnalise/{nom}.md",
                       front_matter({"type": "jeedom-php-personnalise", "fichier": nom})
                       + f"# {nom}\n\n"
                       + "Code PHP personnalisé, appelable depuis les scénarios "
                       + "(`function()`). À reporter tel quel sur une nouvelle "
                       + "installation.\n\n```php\n" + contenu.strip() + "\n```\n")
    run.log(f"{len(fichiers)} fichier(s) PHP personnalisé(s) exporté(s)")
    return len(fichiers)


def _render(run, m: dict) -> str:
    out = [front_matter({"type": "jeedom-materiel", "hote": m.get("hote"),
                         "modele": m.get("modele")})]
    out.append("# Matériel et système hôte\n\n")
    out.append(definition_list([
        ("Hôte", m.get("hote")),
        ("Modèle", m.get("modele")),
        ("Système", m.get("systeme")),
        ("Noyau", m.get("noyau")),
        ("Architecture", m.get("architecture")),
        ("Processeur", m.get("processeur")),
        ("Mémoire", m.get("memoire")),
        ("Fuseau horaire", m.get("fuseau")),
        ("Depuis", m.get("uptime")),
        ("Adresses IP", m.get("reseau")),
        ("Passerelle", m.get("passerelle")),
        ("Installation Jeedom", f"{m.get('install')} ({m.get('taille_install')})"),
        ("PHP", m.get("php")),
        ("MariaDB / MySQL", m.get("mariadb")),
    ]))

    out.append(heading(2, "Dongles radio (chemins stables)"))
    out.append(
        "Ces chemins `/dev/serial/by-id/` sont ceux référencés dans la "
        "configuration des plugins. Ils changent si la clé est remplacée par un "
        "modèle différent : c'est la première chose à corriger après un "
        "remplacement de matériel.\n\n"
    )
    out.append(table(
        ["Chemin stable", "Périphérique", "Rôle probable"],
        [[d["chemin_stable"], d["peripherique"], d["description"]]
         for d in m.get("dongles") or []],
    ))
    if m.get("usb"):
        out.append(heading(3, "Bus USB"))
        out.append("```\n" + m["usb"] + "\n```\n")

    out.append(heading(2, "Stockage"))
    out.append("```\n" + (m.get("disques") or "") + "\n```\n")

    out.append(heading(2, "Services et containers"))
    out.append(table(["Service actif"], [[s] for s in m.get("services") or []]))
    if m.get("containers"):
        out.append(table(["Container", "Image", "État"],
                         [[c["nom"], c["image"], c["etat"]] for c in m["containers"]]))
    if m.get("paquets"):
        out.append(heading(3, "Paquets clés"))
        out.append(table(["Paquet", "Version"],
                         [[k, v] for k, v in sorted(m["paquets"].items())]))
    if m.get("crontab_root"):
        out.append(heading(3, "Tâches cron système (root)"))
        out.append("```\n" + m["crontab_root"] + "\n```\n")
    return "".join(out)
