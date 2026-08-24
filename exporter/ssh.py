"""Accès SSH/SFTP au serveur Jeedom (portable Windows/Linux/macOS via paramiko)."""
from __future__ import annotations

import shlex
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import paramiko


@dataclass
class Result:
    rc: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


class SshError(RuntimeError):
    pass


class Ssh:
    """Exécution de commandes distantes avec élévation sudo optionnelle."""

    def __init__(self, cfg):
        self.host = cfg.get("ssh.host")
        self.port = int(cfg.get("ssh.port", 22))
        self.user = cfg.get("ssh.user", "root")
        self.password = cfg.get("ssh.password")
        self.key_file = cfg.get("ssh.key_file")
        self.key_passphrase = cfg.get("ssh.key_passphrase")
        self.sudo_mode = (cfg.get("ssh.sudo", "auto") or "auto").lower()
        self.sudo_password = cfg.get("ssh.sudo_password")
        self._client: paramiko.SSHClient | None = None
        self._sftp = None
        self._needs_sudo: bool | None = None

    # -- connexion ---------------------------------------------------------
    def __enter__(self) -> "Ssh":
        self.connect()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def connect(self) -> None:
        if self._client:
            return
        if not self.host:
            raise SshError("ssh.host non renseigné dans la configuration")
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = {
            "hostname": self.host,
            "port": self.port,
            "username": self.user,
            "timeout": 15,
            "allow_agent": True,
            "look_for_keys": not (self.key_file or self.password),
        }
        if self.key_file:
            key_path = Path(self.key_file).expanduser()
            self._check_private_key(key_path)
            kwargs["key_filename"] = str(key_path)
            if self.key_passphrase:
                kwargs["passphrase"] = self.key_passphrase
        if self.password:
            kwargs["password"] = self.password
        try:
            client.connect(**kwargs)
        except Exception as exc:  # noqa: BLE001 - remonté tel quel à l'appelant
            raise SshError(f"connexion SSH {self.user}@{self.host}:{self.port} : {exc}") from exc
        self._client = client

    @staticmethod
    def _check_private_key(path: Path) -> None:
        """Erreur explicite sur la confusion clé publique / clé privée."""
        if not path.is_file():
            raise SshError(f"ssh.key_file : {path} introuvable")
        first_line = path.read_text(errors="replace").splitlines()[:1]
        head = first_line[0] if first_line else ""
        if path.suffix == ".pub" or head.startswith(("ssh-", "ecdsa-")):
            private = path.with_suffix("") if path.suffix == ".pub" else None
            hint = f" La clé privée est probablement {private}." if private else ""
            raise SshError(
                f"ssh.key_file pointe sur une clé PUBLIQUE ({path.name}).{hint}"
            )

    def close(self) -> None:
        if self._sftp:
            self._sftp.close()
            self._sftp = None
        if self._client:
            self._client.close()
            self._client = None

    # -- exécution ---------------------------------------------------------
    def run(self, command: str, sudo: bool = False, timeout: int = 300) -> Result:
        self.connect()
        if sudo and self._use_sudo():
            command = self._wrap_sudo(command)
        stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
        if sudo and self._use_sudo() and self.sudo_password:
            stdin.write(self.sudo_password + "\n")
            stdin.flush()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        return Result(stdout.channel.recv_exit_status(), out.strip(), err.strip())

    def _wrap_sudo(self, command: str) -> str:
        flag = "-S" if self.sudo_password else "-n"
        return f"sudo {flag} -p '' bash -lc {shlex.quote(command)}"

    def _use_sudo(self) -> bool:
        if self.sudo_mode == "never":
            return False
        if self.sudo_mode == "always":
            return True
        if self._needs_sudo is None:
            whoami = self.run("id -un", sudo=False)
            self._needs_sudo = whoami.out.strip() != "root"
        return self._needs_sudo

    def sudo_available(self) -> bool:
        return self.run("sudo -n true", sudo=False).ok or bool(self.sudo_password)

    def which(self, binary: str) -> str | None:
        res = self.run(f"command -v {shlex.quote(binary)} 2>/dev/null")
        return res.out.splitlines()[0] if res.ok and res.out else None

    def exists(self, path: str, sudo: bool = True) -> bool:
        return self.run(f"test -e {shlex.quote(path)}", sudo=sudo).ok

    def read_text(self, path: str, sudo: bool = True) -> str | None:
        res = self.run(f"cat {shlex.quote(path)}", sudo=sudo)
        return res.out if res.ok else None

    # -- transfert ---------------------------------------------------------
    @property
    def sftp(self):
        self.connect()
        if self._sftp is None:
            self._sftp = self._client.open_sftp()
        return self._sftp

    def download(self, remote: str, local: Path, sudo: bool = True) -> Path:
        """Rapatrie un fichier. Passe par une copie lisible si sudo est requis."""
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        source = remote
        staged = None
        if sudo and self._use_sudo():
            staged = f"/tmp/jeedomsmartexport-{PurePosixPath(remote).name}"
            copy = self.run(
                f"cp {shlex.quote(remote)} {shlex.quote(staged)} "
                f"&& chown {shlex.quote(self.user)} {shlex.quote(staged)}",
                sudo=True,
            )
            if not copy.ok:
                raise SshError(f"copie de {remote} vers {staged} : {copy.err or copy.out}")
            source = staged
        try:
            self.sftp.get(source, str(local))
        finally:
            if staged:
                self.run(f"rm -f {shlex.quote(staged)}", sudo=True)
        return local

    def stream_to_file(self, command: str, local: Path, sudo: bool = False,
                       timeout: int = 3600) -> Path:
        """Exécute une commande et écrit stdout directement dans un fichier local.

        Utilisé pour mysqldump et tar : rien n'est stocké sur le serveur.
        """
        self.connect()
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        if sudo and self._use_sudo():
            command = self._wrap_sudo(command)
        stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
        if sudo and self._use_sudo() and self.sudo_password:
            stdin.write(self.sudo_password + "\n")
            stdin.flush()
        with local.open("wb") as handle:
            while chunk := stdout.channel.recv(65536):
                handle.write(chunk)
        err = stderr.read().decode("utf-8", "replace").strip()
        rc = stdout.channel.recv_exit_status()
        if rc != 0:
            local.unlink(missing_ok=True)
            raise SshError(f"commande distante en échec (rc={rc}) : {err[:500]}")
        return local

    def list_dir(self, path: str) -> list[tuple[str, bool, int]]:
        try:
            entries = self.sftp.listdir_attr(path)
        except OSError:
            return []
        return [(e.filename, stat.S_ISDIR(e.st_mode or 0), e.st_size or 0) for e in entries]
