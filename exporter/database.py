"""Dumps de la base Jeedom et description du schéma.

Deux dumps distincts : la configuration (restaurable et lisible) d'un côté,
l'historique des mesures de l'autre — ce dernier pèse l'essentiel de la base et
n'est pas nécessaire pour reconstruire une installation.
"""
from __future__ import annotations

from .markdown import front_matter, heading, table

DIR = "08-base-de-donnees"


def run_stage(run) -> dict:
    sql = run.sql
    if sql is None:
        raise RuntimeError("accès SQL indisponible (SSH requis)")

    tables = sql.tables()
    history = [t for t in run.cfg.get("database.history_tables", []) or []]
    present = {t["table"] for t in tables}
    history = [t for t in history if t in present]

    resultat = {"tables": len(tables), "version": sql.version()}

    config_dump = run.path(f"{DIR}/jeedom-config.sql.gz")
    sql.dump(config_dump, ignore=history)
    run.record_dir(DIR)
    resultat["dump_config_octets"] = config_dump.stat().st_size
    run.log(f"dump de configuration : {_mo(config_dump.stat().st_size)}")

    if run.cfg.get("database.dump_history", False) and history:
        history_dump = run.path(f"{DIR}/jeedom-history.sql.gz")
        sql.dump(history_dump, tables=history)
        resultat["dump_history_octets"] = history_dump.stat().st_size
        run.log(f"dump de l'historique ({', '.join(history)}) : "
                f"{_mo(history_dump.stat().st_size)}")
    else:
        resultat["dump_history_octets"] = 0
        run.log(f"historique non sauvegardé (database.dump_history=false) : "
                f"{', '.join(history) or 'aucune table'}")

    run.record_dir(DIR)
    run.write_text(f"{DIR}/schema.md", _render_schema(run, sql, tables, history, resultat))
    run.write_json(f"{DIR}/raw/tables.json", tables)
    return resultat


def _render_schema(run, sql, tables: list, history: list, resultat: dict) -> str:
    total = sum(t.get("octets") or 0 for t in tables)
    out = [front_matter({"type": "jeedom-base", "tables": len(tables),
                         "moteur": resultat["version"]})]
    out.append("# Base de données\n\n")
    out.append(_definition(sql, resultat, total, history))
    out.append(heading(2, "Restauration"))
    out.append(
        "```bash\n"
        "# structure et configuration\n"
        f"zcat jeedom-config.sql.gz | mysql -u <user> -p {sql.creds['dbname']}\n"
        "# historique des mesures (si exporté)\n"
        f"zcat jeedom-history.sql.gz | mysql -u <user> -p {sql.creds['dbname']}\n"
        "```\n\n"
        "Les identifiants de la base figurent dans le fichier de secrets ; sur une "
        "installation neuve, ils sont dans `core/config/common.config.php`.\n"
    )
    out.append(heading(2, f"Tables ({len(tables)})"))
    out.append(table(
        ["Table", "Lignes", "Taille", "Moteur", "Dans le dump de configuration"],
        [[t["table"], t.get("lignes"), _mo(t.get("octets") or 0), t.get("moteur"),
          "non" if t["table"] in history else "oui"] for t in tables],
    ))
    return "".join(out)


def _definition(sql, resultat: dict, total: int, history: list) -> str:
    from .markdown import definition_list

    return definition_list([
        ("Moteur", resultat["version"]),
        ("Base", sql.creds["dbname"]),
        ("Hôte", sql.creds.get("host")),
        ("Tables", resultat["tables"]),
        ("Taille totale", _mo(total)),
        ("Tables d'historique", ", ".join(history) or "aucune"),
        ("Dump de configuration", _mo(resultat.get("dump_config_octets") or 0)),
        ("Dump d'historique", _mo(resultat.get("dump_history_octets") or 0)
         if resultat.get("dump_history_octets") else "non exporté"),
    ])


def _mo(octets: int) -> str:
    if octets < 1024:
        return f"{octets} o"
    if octets < 1024 ** 2:
        return f"{octets / 1024:.0f} Ko"
    if octets < 1024 ** 3:
        return f"{octets / 1024 ** 2:.1f} Mo"
    return f"{octets / 1024 ** 3:.2f} Go"
