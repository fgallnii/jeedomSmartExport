"""Orchestration d'un export : arborescence, journal, manifeste, secrets."""
from __future__ import annotations

import json
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import yaml

from . import __version__
from .redact import Redactor
from .local import Local, est_local
from .ssh import Ssh, SshError

RUN_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}$")


def _bref(value) -> str:
    """Valeur de synthèse lisible dans un tableau : les listes sont comptées."""
    if isinstance(value, (list, tuple)):
        return f"{len(value)} élément(s)"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "…"


class ExportRun:
    def __init__(self, cfg, base_dir: Path):
        self.cfg = cfg
        self.started = datetime.now()
        self.stamp = self.started.strftime("%Y-%m-%d_%H%M")
        self.base = Path(cfg.get("output.path", "./export"))
        if not self.base.is_absolute():
            self.base = (base_dir / self.base).resolve()
        layout = cfg.get("output.layout", "timestamped")
        self.root = self.base / (self.stamp if layout == "timestamped" else "current")
        self.root.mkdir(parents=True, exist_ok=True)
        self.redactor = Redactor(cfg)
        self.base_dir = base_dir
        self.log_lines: list[str] = []
        self.manifest = {
            "outil": f"jeedomSmartExport {__version__}",
            "genere_le": self.started.isoformat(timespec="seconds"),
            "cible": cfg.get("jeedom.url"),
            "mode_secrets": self.redactor.mode,
            "etapes": {},
            "fichiers": [],
        }
        self.data: dict = {}  # partagé entre étapes (jeedom ↔ zigbee ↔ zwave)
        self._ssh: Ssh | None = None
        self._ssh_error: str | None = None
        self._sql = None
        self._sql_error: str | None = None

    # -- accès serveur (partagés par les étapes) ---------------------------
    @property
    def ssh(self) -> Ssh | None:
        """Connexion SSH unique, réutilisée par toutes les étapes."""
        if self._ssh or self._ssh_error:
            return self._ssh
        if not self.cfg.get("ssh.enabled", True):
            self._ssh_error = "ssh.enabled=false"
            return None
        local = est_local(self.cfg)
        try:
            client = Local(self.cfg) if local else Ssh(self.cfg)
            client.connect()
        except SshError as exc:
            self._ssh_error = str(exc)
            self.log(f"{'exécution locale' if local else 'SSH'} indisponible : {exc}")
            return None
        if local:
            self.log("mode local : exécution sur la machine qui héberge Jeedom")
        self._ssh = client
        return client

    @property
    def sql(self):
        """Client SQL, construit à la demande sur la connexion SSH."""
        if self._sql or self._sql_error:
            return self._sql
        ssh = self.ssh
        if ssh is None:
            self._sql_error = self._ssh_error or "SSH indisponible"
            return None
        from .sql import SqlClient

        try:
            self._sql = SqlClient(ssh, self.cfg)
        except Exception as exc:  # noqa: BLE001 - dégradation contrôlée
            self._sql_error = str(exc)
            self.log(f"SQL indisponible : {exc}")
            return None
        return self._sql

    # -- journal -----------------------------------------------------------
    def log(self, message: str) -> None:
        line = f"{datetime.now().strftime('%H:%M:%S')}  {message}"
        self.log_lines.append(line)
        print(f"  {message}")

    @contextmanager
    def stage(self, name: str, label: str):
        self.log(f"▶ {label}")
        entry = {"libelle": label, "statut": "en cours",
                 "debut": datetime.now().isoformat(timespec="seconds")}
        self.manifest["etapes"][name] = entry
        try:
            yield entry
        except Exception as exc:  # noqa: BLE001 - une étape KO ne casse pas l'export
            entry["statut"] = "échec"
            entry["erreur"] = f"{type(exc).__name__}: {exc}"
            self.log(f"✗ {label} : {entry['erreur']}")
        else:
            # Une étape peut avoir posé elle-même un statut nuancé (ex. "partiel").
            if entry["statut"] == "en cours":
                entry["statut"] = "ok"
            self.log(f"✓ {label}")
        finally:
            entry["fin"] = datetime.now().isoformat(timespec="seconds")

    # -- écriture ----------------------------------------------------------
    def path(self, relative: str) -> Path:
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def write_text(self, relative: str, text: str) -> Path:
        target = self.path(relative)
        target.write_text(self.redactor.text(text), encoding="utf-8")
        self._record(relative, target)
        return target

    def write_json(self, relative: str, data, scrub: bool = True) -> Path:
        payload = self.redactor.scrub(data) if scrub else data
        target = self.path(relative)
        target.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        self._record(relative, target)
        return target

    def write_bytes(self, relative: str, data: bytes) -> Path:
        target = self.path(relative)
        target.write_bytes(data)
        self._record(relative, target)
        return target

    def record_dir(self, relative: str) -> int:
        """Comptabilise dans le manifeste des fichiers déposés directement (SFTP, tar)."""
        base = self.root / relative
        count = 0
        for path in sorted(base.rglob("*")):
            if path.is_file():
                self._record(str(path.relative_to(self.root)), path)
                count += 1
        return count

    def _record(self, relative: str, target: Path) -> None:
        self.manifest["fichiers"].append(
            {"chemin": relative.replace("\\", "/"), "octets": target.stat().st_size}
        )

    # -- clôture -----------------------------------------------------------
    def finalize(self) -> Path:
        if self._ssh:
            self._ssh.close()
            self._ssh = None
        self._write_readme()
        self._write_secrets()
        self.manifest["duree_s"] = round(
            (datetime.now() - self.started).total_seconds(), 1
        )
        (self.root / "MANIFEST.json").write_text(
            json.dumps(self.manifest, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        (self.root / "logs").mkdir(exist_ok=True)
        (self.root / "logs" / "export.log").write_text(
            "\n".join(self.log_lines) + "\n", encoding="utf-8"
        )
        self._mark_latest()
        self._prune()
        return self.root

    def _write_readme(self) -> None:
        """Point d'entrée de l'export : ce qu'il contient et où regarder."""
        sections = [
            ("00-systeme", "Système, configuration globale, plugins, utilisateurs"),
            ("01-lieux", "Pièces et objets, arborescence des lieux"),
            ("02-equipements", "Fiche par équipement (Jeedom + Z-Wave/Zigbee fusionnés)"),
            ("03-scenarios", "Scénarios, déclencheurs et code"),
            ("04-variables", "Variables Jeedom"),
            ("05-interactions", "Interactions (commandes vocales)"),
            ("06-zwave", "Réseau Z-Wave, contrôleur, nœuds, sauvegarde NVM"),
            ("07-zigbee", "Réseau Zigbee, coordinateur, périphériques"),
            ("08-base-de-donnees", "Dumps SQL et description du schéma"),
            ("09-filesystem", "Archives Jeedom et fichiers de configuration"),
            ("10-reprovisioning", "Guide de reconstruction et tableaux machine"),
        ]
        lines = [
            f"# Export Jeedom — {self.stamp}\n",
            "\n| | |\n|---|---|\n",
            f"| Source | {self.cfg.get('jeedom.url')} |\n",
            f"| Généré le | {self.started.strftime('%d/%m/%Y %H:%M')} |\n",
            f"| Outil | jeedomSmartExport {__version__} |\n",
            f"| Mode secrets | `{self.redactor.mode}` |\n",
            "\n## Étapes\n\n",
        ]
        rows = ["| Étape | Statut | Détail |", "|---|---|---|"]
        for name, entry in self.manifest["etapes"].items():
            detail = ", ".join(
                f"{k}={_bref(v)}" for k, v in entry.items()
                if k not in ("libelle", "statut", "debut", "fin", "erreur")
            )
            rows.append(f"| {entry['libelle']} | {entry['statut']} | "
                        f"{entry.get('erreur') or detail or '—'} |")
        lines.append("\n".join(rows) + "\n")
        lines.append("\n## Contenu\n\n")
        for directory, label in sections:
            present = (self.root / directory).is_dir()
            marker = f"[{directory}]({directory}/)" if present else f"~~{directory}~~"
            lines.append(f"- {marker} — {label}"
                         f"{'' if present else ' _(non produit lors de cet export)_'}\n")
        lines.append(
            "\n## Zones non masquées\n\n"
            "Le masquage des secrets ne s'applique qu'aux documents produits par "
            "l'export. Les copies de fichiers sources et les sauvegardes binaires "
            "sont conservées telles quelles, car leur intérêt est justement d'être "
            "restaurables :\n\n"
            "| Emplacement | Contient |\n|---|---|\n"
            "| `06-zwave/raw/store/` | réglages Zwave-JS-UI, cache du driver |\n"
            "| `06-zwave/raw/nvm/` | mémoire du contrôleur, clés de chiffrement incluses |\n"
            "| `07-zigbee/raw/store/` | clé réseau Zigbee, base des équipements appairés |\n"
            "| `08-base-de-donnees/` | dump SQL complet, dont les clés stockées par Jeedom |\n"
            "| `09-filesystem/` | archives brutes, dont certificats et clés privées |\n\n"
            "Traiter ces dossiers comme le fichier de secrets : ni dépôt public, ni "
            "partage tel quel.\n"
            "\n## Lecture par une IA\n\n"
            "Chaque fiche Markdown porte un en-tête YAML (`type`, `nom`, `marque`, "
            "`modele`, `protocole`) et les données brutes correspondantes sont "
            "conservées en JSON dans les sous-dossiers `raw/`. `MANIFEST.json` liste "
            "tous les fichiers produits ainsi que le statut de chaque étape.\n"
        )
        (self.root / "README.md").write_text("".join(lines), encoding="utf-8")

    def _write_secrets(self) -> None:
        payload = self.redactor.secrets_payload()
        if self.redactor.mode == "clear" or not payload:
            return
        target = Path(self.cfg.get("secrets.file", "secrets/secrets.yaml"))
        if not target.is_absolute():
            target = self.base_dir / target
        target = target.with_name(f"{self.stamp}-{target.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "# Secrets extraits de l'export " + self.stamp + "\n"
            "# À conserver hors du dossier d'export partageable.\n"
            + yaml.safe_dump(payload, allow_unicode=True, sort_keys=True),
            encoding="utf-8",
        )
        try:
            target.chmod(0o600)
        except OSError:
            pass  # Windows : ACL par défaut du profil utilisateur
        self.manifest["fichier_secrets"] = str(target)
        self.log(f"secrets isolés dans {target} ({len(payload)} entrées)")

    def _mark_latest(self) -> None:
        if self.cfg.get("output.layout", "timestamped") != "timestamped":
            return
        link = self.base / "latest"
        try:
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(self.root.name, target_is_directory=True)
        except OSError:
            # Windows sans privilège de création de lien : repli sur un fichier
            (self.base / "latest.txt").write_text(self.root.name + "\n", encoding="utf-8")

    def _prune(self) -> None:
        keep = int(self.cfg.get("output.keep_last", 5) or 0)
        if keep <= 0 or self.cfg.get("output.layout") != "timestamped":
            return
        runs = sorted(
            (p for p in self.base.iterdir() if p.is_dir() and RUN_DIR.match(p.name)),
            key=lambda p: p.name,
        )
        for old in runs[:-keep]:
            self.log(f"rétention : suppression de {old.name}")
            shutil.rmtree(old, ignore_errors=True)
