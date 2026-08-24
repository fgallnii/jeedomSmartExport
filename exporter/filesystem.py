"""Sauvegarde du filesystem : archive native Jeedom et archive ciblée.

La sauvegarde native de Jeedom est le moyen supporté de restaurer une
installation ; elle est produite quotidiennement par le cœur. On rapatrie la plus
récente. L'archive ciblée complète avec ce qui n'y est pas forcément exploitable
directement : configuration du cœur, données des plugins domotiques, broker MQTT.
"""
from __future__ import annotations

import shlex
from datetime import datetime

from .markdown import definition_list, front_matter, heading, table

DIR = "09-filesystem"


def run_stage(run) -> dict:
    ssh = run.ssh
    if ssh is None:
        raise RuntimeError("accès SSH requis")
    install = run.cfg.get("jeedom.install_path", "/var/www/html").rstrip("/")
    resultat = {}
    lignes = []

    if run.cfg.get("filesystem.native_backup", True):
        backup = _latest_backup(ssh, install)
        if backup:
            name, size, age = backup
            local = run.path(f"{DIR}/{name}")
            run.log(f"rapatriement de la sauvegarde native {name} "
                    f"({_mo(size)}, {age} j)")
            ssh.download(f"{install}/backup/{name}", local)
            resultat["backup_natif"] = name
            resultat["backup_natif_octets"] = local.stat().st_size
            resultat["backup_natif_age_jours"] = age
            lignes.append(("Sauvegarde native", f"`{name}` — {_mo(size)}, {age} jour(s)"))
        else:
            run.log("aucune sauvegarde native trouvée dans "
                    f"{install}/backup — vérifie la tâche de sauvegarde Jeedom")
            lignes.append(("Sauvegarde native", "ABSENTE"))

    chemins = _resolve_paths(run, ssh, install)
    if chemins:
        archive = run.path(f"{DIR}/config-et-plugins.tar.gz")
        exclusions = " ".join(
            f"--exclude={shlex.quote(pattern)}"
            for pattern in run.cfg.get("filesystem.exclude", []) or []
        )
        cibles = " ".join(shlex.quote(path) for path in chemins)
        run.log(f"archive ciblée de {len(chemins)} chemin(s)")
        ssh.stream_to_file(
            f"tar czf - {exclusions} --ignore-failed-read {cibles} 2>/dev/null",
            archive, sudo=True, timeout=1800,
        )
        resultat["archive_ciblee_octets"] = archive.stat().st_size
        lignes.append(("Archive ciblée",
                       f"`config-et-plugins.tar.gz` — {_mo(archive.stat().st_size)}"))
        resultat["chemins"] = chemins

    run.record_dir(DIR)
    run.write_text(f"{DIR}/inventaire.md", _render(run, install, lignes, chemins, resultat))
    return resultat


def _latest_backup(ssh, install: str):
    """Nom, taille et ancienneté de la sauvegarde native la plus récente."""
    listing = ssh.run(
        f"ls -t {shlex.quote(install)}/backup/*.tar.gz 2>/dev/null | head -1"
    ).out.strip()
    if not listing:
        return None
    name = listing.split("/")[-1]
    stat = ssh.run(f"stat -c '%s %Y' {shlex.quote(listing)}").out.split()
    if len(stat) != 2:
        return name, 0, 0
    size, mtime = int(stat[0]), int(stat[1])
    age = (datetime.now() - datetime.fromtimestamp(mtime)).days
    return name, size, age


def _resolve_paths(run, ssh, install: str) -> list[str]:
    """Chemins à archiver, absolus, filtrés sur ceux qui existent réellement."""
    candidats = list(run.cfg.get("filesystem.extra_paths", []) or [])
    for clef, defaut in (("zwave_js_ui.store_path", "plugins/zwavejs/data"),
                         ("zigbee2mqtt.data_path", "plugins/z2m/data")):
        configured = run.cfg.get(clef)
        candidats.append(configured or defaut)
    if run.cfg.get("mqtt.enabled", False):
        candidats.extend(run.cfg.get("mqtt.config_paths", []) or [])

    chemins = []
    for candidat in candidats:
        path = candidat if str(candidat).startswith("/") else f"{install}/{candidat}"
        for resolu in _expand(ssh, path):
            if resolu not in chemins:
                chemins.append(resolu)
        if "*" not in path and not ssh.exists(path):
            run.log(f"chemin ignoré (absent) : {path}")
    return chemins


def _expand(ssh, path: str) -> list[str]:
    """Résout un chemin, en développant les jokers sur le serveur."""
    if "*" not in path:
        return [path] if ssh.exists(path) else []
    listing = ssh.run(f"ls -d {path} 2>/dev/null").out
    return [line.strip() for line in listing.splitlines() if line.strip()]


def _render(run, install: str, lignes, chemins, resultat) -> str:
    out = [front_matter({"type": "jeedom-filesystem"})]
    out.append("# Filesystem\n\n")
    out.append(definition_list([("Installation", install)] + lignes))
    if chemins:
        out.append(heading(2, "Contenu de l'archive ciblée"))
        out.append(table(["Chemin"], [[path] for path in chemins]))
    out.append(heading(2, "Sensibilité de ces archives"))
    out.append(
        "Les archives de cette section sont **du contenu brut, non masqué** : elles "
        "embarquent les mots de passe et clés des plugins, les certificats et clés "
        "privées du broker MQTT (`mosquitto.key`), les clés de chiffrement Z-Wave et "
        "la clé réseau Zigbee. Le masquage appliqué aux fichiers Markdown ne les "
        "concerne pas.\n\n"
        "À traiter au même niveau de confidentialité que le fichier de secrets : pas "
        "de dépôt Git public, pas de partage tel quel avec un tiers ou un service "
        "d'analyse.\n"
    )

    out.append(heading(2, "Restauration"))
    out.append(
        "La sauvegarde native se restaure depuis l'interface Jeedom "
        "(Réglages → Système → Sauvegardes → Restaurer) ou en la déposant dans "
        f"`{install}/backup/` avant restauration. Elle contient le cœur, les "
        "plugins et un dump de la base.\n\n"
        "L'archive ciblée se déploie manuellement :\n\n"
        "```bash\n"
        "tar xzf config-et-plugins.tar.gz -C /\n"
        "chown -R www-data:www-data " + install + "\n"
        "```\n\n"
        "Elle sert surtout à récupérer les données des plugins domotiques "
        "(store Zwave-JS-UI, données Zigbee2MQTT) indépendamment d'une "
        "restauration complète.\n"
    )
    return "".join(out)


def _mo(octets: int) -> str:
    from .database import _mo as format_size

    return format_size(octets)
