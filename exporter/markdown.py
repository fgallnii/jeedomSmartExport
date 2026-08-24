"""Aides à la génération de Markdown lisible par un humain et par une IA."""
from __future__ import annotations

import re
import unicodedata

NA = "—"


def slug(value: str, fallback: str = "sans-nom") -> str:
    """Nom de fichier stable, sans accent ni caractère problématique."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or fallback


def cell(value) -> str:
    """Valeur affichable dans une cellule de tableau Markdown."""
    if value is None or value == "":
        return NA
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, (list, tuple)):
        return ", ".join(cell(v) for v in value) if value else NA
    if isinstance(value, dict):
        return ", ".join(f"{k}={cell(v)}" for k, v in value.items()) or NA
    return str(value).replace("|", "\\|").replace("\n", " ").strip() or NA


def table(headers: list[str], rows: list[list]) -> str:
    if not rows:
        return "_Aucune donnée._\n"
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def definition_list(pairs: list[tuple[str, object]]) -> str:
    """Rendu clé/valeur en tableau à deux colonnes (stable pour du diff)."""
    rows = [[label, value] for label, value in pairs]
    return table(["Champ", "Valeur"], rows)


def front_matter(data: dict) -> str:
    """En-tête YAML minimal : facilite l'indexation par une IA."""
    lines = ["---"]
    for key, value in data.items():
        if isinstance(value, (list, tuple)):
            rendered = "[" + ", ".join(f'"{v}"' for v in value) + "]"
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (int, float)):
            rendered = str(value)
        elif value is None:
            rendered = '""'
        else:
            rendered = '"' + str(value).replace('"', "'") + '"'
        lines.append(f"{key}: {rendered}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def heading(level: int, text: str) -> str:
    return f"\n{'#' * level} {text}\n\n"
