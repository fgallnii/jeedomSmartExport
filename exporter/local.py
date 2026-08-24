"""Exécution locale, pour faire tourner l'outil sur la machine qui héberge Jeedom.

Même surface que `Ssh`, sans réseau : les commandes passent par un shell local, les
fichiers sont copiés au lieu d'être transférés. Cela évite d'exiger un SSH vers
soi-même, qui suppose une paire de clés dédiée sur la machine — condition rarement
remplie et inutile.

Le choix du transport se fait dans `ssh.mode` : `auto` bascule en local quand
`ssh.host` est vide, `localhost` ou une adresse de boucle.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from .ssh import Result, SshError

HOTES_LOCAUX = {"", "localhost", "127.0.0.1", "::1"}


def est_local(cfg) -> bool:
    mode = (cfg.get("ssh.mode", "auto") or "auto").lower()
    if mode == "local":
        return True
    if mode in ("distant", "remote", "ssh"):
        return False
    return str(cfg.get("ssh.host") or "").strip().lower() in HOTES_LOCAUX


class Local:
    """Transport local : mêmes méthodes que `Ssh`, exécutées sur place."""

    def __init__(self, cfg):
        self.sudo_mode = (cfg.get("ssh.sudo", "auto") or "auto").lower()
        self.sudo_password = cfg.get("ssh.sudo_password")
        self.user = os.environ.get("USER") or "local"
        self._needs_sudo: bool | None = None

    # -- cycle de vie ------------------------------------------------------
    def __enter__(self) -> "Local":
        self.connect()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def connect(self) -> None:
        if not shutil.which("bash"):
            raise SshError("bash est requis pour le mode local")

    def close(self) -> None:
        return None

    # -- exécution ---------------------------------------------------------
    def run(self, command: str, sudo: bool = False, timeout: int = 300) -> Result:
        if sudo and self._use_sudo():
            command = self._wrap_sudo(command)
        try:
            acheve = subprocess.run(["bash", "-c", command], capture_output=True,
                                    text=True, timeout=timeout,
                                    input=(self.sudo_password + "\n")
                                    if (sudo and self.sudo_password) else None)
        except subprocess.TimeoutExpired:
            return Result(124, "", f"délai dépassé après {timeout} s")
        return Result(acheve.returncode, (acheve.stdout or "").strip(),
                      (acheve.stderr or "").strip())

    def _wrap_sudo(self, command: str) -> str:
        flag = "-S" if self.sudo_password else "-n"
        return f"sudo {flag} -p '' bash -lc {shlex.quote(command)}"

    def _use_sudo(self) -> bool:
        if self.sudo_mode == "never":
            return False
        if self.sudo_mode == "always":
            return True
        if self._needs_sudo is None:
            self._needs_sudo = os.geteuid() != 0
        return self._needs_sudo

    def sudo_available(self) -> bool:
        return self.run("sudo -n true").ok or bool(self.sudo_password)

    def which(self, binary: str) -> str | None:
        chemin = shutil.which(binary)
        if chemin:
            return chemin
        res = self.run(f"command -v {shlex.quote(binary)} 2>/dev/null")
        return res.out.splitlines()[0] if res.ok and res.out else None

    def exists(self, path: str, sudo: bool = True) -> bool:
        if Path(path).exists():
            return True
        # Un chemin peut n'être lisible qu'avec élévation.
        return self.run(f"test -e {shlex.quote(path)}", sudo=sudo).ok

    def read_text(self, path: str, sudo: bool = True) -> str | None:
        cible = Path(path)
        try:
            return cible.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError):
            res = self.run(f"cat {shlex.quote(path)}", sudo=sudo)
            return res.out if res.ok else None

    # -- transfert ---------------------------------------------------------
    def download(self, remote: str, local: Path, sudo: bool = True) -> Path:
        """« Télécharger » se réduit à copier, avec élévation si nécessaire."""
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(remote, local)
            return local
        except OSError:
            res = self.run(f"cat {shlex.quote(str(remote))} > {shlex.quote(str(local))}",
                           sudo=sudo)
            if not res.ok:
                local.unlink(missing_ok=True)
                raise SshError(f"copie de {remote} impossible : {res.err or res.out}")
            return local

    def stream_to_file(self, command: str, local: Path, sudo: bool = False,
                       timeout: int = 3600) -> Path:
        """Exécute une commande et écrit sa sortie standard dans un fichier."""
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        if sudo and self._use_sudo():
            command = self._wrap_sudo(command)
        with local.open("wb") as sortie:
            processus = subprocess.Popen(["bash", "-c", command], stdout=sortie,
                                         stderr=subprocess.PIPE,
                                         stdin=subprocess.PIPE if self.sudo_password else None)
            if self.sudo_password and processus.stdin:
                processus.stdin.write((self.sudo_password + "\n").encode())
                processus.stdin.flush()
            _, erreur = processus.communicate(timeout=timeout)
        if processus.returncode != 0:
            local.unlink(missing_ok=True)
            raise SshError(f"commande en échec (rc={processus.returncode}) : "
                           f"{(erreur or b'').decode('utf-8', 'replace')[:500]}")
        return local

    def list_dir(self, path: str) -> list[tuple[str, bool, int]]:
        dossier = Path(path)
        try:
            entrees = list(dossier.iterdir())
        except OSError:
            # Repli avec élévation, pour les dossiers appartenant à www-data
            res = self.run(f"ls -lA {shlex.quote(path)} 2>/dev/null | tail -n +1", sudo=True)
            out = []
            for ligne in res.out.splitlines():
                morceaux = ligne.split(None, 8)
                if len(morceaux) >= 9:
                    out.append((morceaux[8], ligne.startswith("d"),
                                int(morceaux[4]) if morceaux[4].isdigit() else 0))
            return out
        resultat = []
        for entree in entrees:
            try:
                resultat.append((entree.name, entree.is_dir(), entree.stat().st_size))
            except OSError:
                resultat.append((entree.name, False, 0))
        return resultat
