"""Accès SQL à la base Jeedom, à travers le client mysql du serveur (via SSH).

Deux besoins distincts :
- lire des tables non exposées par l'API (variables, interactions, config) ;
- produire des dumps restaurables.

Les lignes sont récupérées en JSON (`JSON_OBJECT`) plutôt qu'en TSV : le code des
scénarios et les configurations contiennent des retours à la ligne et des
tabulations qui rendraient le TSV ambigu. `--raw` est indispensable, sinon le
client mysql double les échappements du JSON.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path

from .ssh import Ssh, SshError


def read_db_config(ssh: Ssh, install_path: str) -> dict:
    """Identifiants MySQL de Jeedom, lus via PHP (insensible au format du fichier)."""
    config_file = f"{install_path}/core/config/common.config.php"
    php = f"require {json.dumps(config_file)}; echo json_encode($CONFIG['db'] ?? []);"
    result = ssh.run(f"php -r {shlex.quote(php)}", sudo=True)
    if result.ok and result.out.strip().startswith("{"):
        try:
            return json.loads(result.out.strip())
        except ValueError:
            pass
    return {}


class SqlClient:
    def __init__(self, ssh: Ssh, cfg):
        self.ssh = ssh
        self.cfg = cfg
        self.creds = self._resolve()
        self._columns: dict[str, list[str]] = {}

    def _resolve(self) -> dict:
        creds = {
            "host": self.cfg.get("database.host"),
            "port": self.cfg.get("database.port", 3306),
            "dbname": self.cfg.get("database.name"),
            "username": self.cfg.get("database.user"),
            "password": self.cfg.get("database.password"),
        }
        if not (creds["username"] and creds["dbname"]):
            found = read_db_config(self.ssh, self.cfg.get("jeedom.install_path", "/var/www/html"))
            creds = {**creds, **{k: v for k, v in found.items() if v}}
        if not (creds.get("username") and creds.get("dbname")):
            raise SshError(
                "identifiants MySQL introuvables : renseigne la section `database` "
                "de config.yaml"
            )
        creds.setdefault("host", "localhost")
        return creds

    # -- exécution ---------------------------------------------------------
    def _command(self, binary: str, arguments: str, pipe: str = "") -> str:
        """Commande shell isolant les identifiants dans un fichier temporaire 0600."""
        defaults = (
            "[client]\n"
            f"host={self.creds.get('host') or 'localhost'}\n"
            f"port={self.creds.get('port') or 3306}\n"
            f"user={self.creds['username']}\n"
            f'password="{self.creds.get("password", "")}"\n'
        )
        script = (
            "umask 077; f=$(mktemp); printf %s " + shlex.quote(defaults) + " > $f; "
            f"{binary} --defaults-extra-file=$f {arguments} "
            f"{shlex.quote(self.creds['dbname'])}{pipe}; "
            "rc=${PIPESTATUS[0]}; rm -f $f; exit $rc"
        )
        # `PIPESTATUS` n'existe pas sous dash : on force bash pour que l'échec de
        # mysqldump derrière le pipe vers gzip ne soit pas avalé.
        return f"bash -c {shlex.quote(script)}"

    def query(self, sql: str) -> str:
        command = self._command("mysql", f"-B -N --raw -e {shlex.quote(sql)}")
        result = self.ssh.run(command, sudo=True, timeout=600)
        if not result.ok:
            raise SshError(f"requête SQL en échec : {(result.err or result.out)[:300]}")
        return result.out

    def scalar(self, sql: str) -> str:
        return self.query(sql).strip().splitlines()[0] if self.query(sql).strip() else ""

    def columns(self, table: str) -> list[str]:
        if table not in self._columns:
            raw = self.query(
                "SELECT column_name FROM information_schema.columns "
                f"WHERE table_schema=DATABASE() AND table_name={_lit(table)} "
                "ORDER BY ordinal_position;"
            )
            self._columns[table] = [line.strip() for line in raw.splitlines() if line.strip()]
        return self._columns[table]

    def rows(self, table: str, where: str = "", order: str = "", limit: int = 0) -> list[dict]:
        """Lignes d'une table sous forme de dictionnaires."""
        columns = self.columns(table)
        if not columns:
            return []
        pairs = ", ".join(f"{_lit(c)}, `{c}`" for c in columns)
        sql = f"SELECT JSON_OBJECT({pairs}) FROM `{table}`"
        if where:
            sql += f" WHERE {where}"
        if order:
            sql += f" ORDER BY {order}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        out = []
        for line in self.query(sql + ";").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # ligne tronquée ou binaire : ignorée, signalée par l'écart de compte
        return out

    def tables(self) -> list[dict]:
        raw = self.query(
            "SELECT JSON_OBJECT('table', table_name, 'lignes', table_rows, "
            "'octets', data_length + index_length, 'moteur', engine, "
            "'collation', table_collation) "
            "FROM information_schema.tables WHERE table_schema=DATABASE() "
            "ORDER BY (data_length + index_length) DESC;"
        )
        return [json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")]

    def version(self) -> str:
        return self.query("SELECT VERSION();").strip()

    # -- dumps -------------------------------------------------------------
    def dump(self, local: Path, tables: list[str] | None = None,
             ignore: list[str] | None = None, no_data: list[str] | None = None) -> Path:
        """Dump compressé, transféré en flux (rien n'est stocké sur le serveur)."""
        arguments = ["--single-transaction", "--quick", "--default-character-set=utf8mb4",
                     "--routines", "--events", "--triggers", "--no-tablespaces"]
        for table in ignore or []:
            arguments.append(f"--ignore-table={self.creds['dbname']}.{table}")
        binary = "mysqldump" if self.ssh.which("mysqldump") else "mariadb-dump"
        suffix = " " + " ".join(shlex.quote(t) for t in tables) if tables else ""
        command = self._command(binary, " ".join(arguments), pipe=f"{suffix} | gzip -c")
        return self.ssh.stream_to_file(command, local, sudo=True, timeout=3600)


def _lit(value: str) -> str:
    """Littéral SQL simple-quoté (noms de colonnes/tables issus du schéma)."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"
