"""Masquage des secrets et des données personnelles.

Un seul point de passage : tout ce qui est écrit dans l'export traverse le
Redactor. Les valeurs réelles sont collectées à part et écrites dans le fichier
de secrets selon `secrets.mode`.
"""
from __future__ import annotations

import re

# Noms de clés considérés comme secrets (comparaison sur le nom, insensible à la casse)
SECRET_KEY = re.compile(
    r"(?:^|_|\b)(?:password|passwd|pwd|secret|token|apikey|api_key|"
    r"network_key|networkkey|securitykeys|securitykeyslongrange|security_keys|"
    # Jeedom stocke les clés de chiffrement Z-Wave en clair dans sa table config,
    # sous des noms que les motifs génériques ne couvrent pas.
    r"s0key[a-z_]*|s2key[a-z_]*|networkkey[a-z_]*|"
    r"psk|passphrase|private_key|privatekey|credential|credentials|jwt|bearer|"
    # un cookie de session vaut un mot de passe le temps de sa validité
    r"cookie[a-z_]*|session_?id|jsessionid)"
    r"(?:$|_|\b)",
    re.IGNORECASE,
)
GPS_KEY = re.compile(r"^(latitude|longitude|lat|lng|lon|coord|coordinates|address|adresse)$", re.IGNORECASE)
MASK = "****"
# Jeedom stocke ses valeurs sensibles chiffrées avec ce préfixe : quel que soit
# le nom de la clé, une telle valeur est un secret.
VALEUR_CHIFFREE = "crypt:"


def _valeur_sensible(value) -> bool:
    return isinstance(value, str) and value.startswith(VALEUR_CHIFFREE)


class Redactor:
    def __init__(self, cfg):
        mode = (cfg.get("secrets.mode", "separate") or "separate").lower()
        self.mode = mode if mode in ("separate", "clear", "masked") else "separate"
        self.redact_gps = bool(cfg.get("privacy.redact_gps", False))
        self.redact_names = bool(cfg.get("privacy.redact_names", False))
        self.extra = [str(s) for s in (cfg.get("privacy.extra_redactions", []) or []) if s]
        self.names: list[str] = []
        self.secrets: dict[str, object] = {}

    # -- collecte ----------------------------------------------------------
    def add_secret(self, path: str, value) -> None:
        if value in (None, "", MASK):
            return
        self.secrets[path] = value

    def learn_names(self, names) -> None:
        """Enregistre des noms de personnes à masquer si privacy.redact_names."""
        self.names.extend(n for n in names if n and len(str(n)) > 2)

    # -- application -------------------------------------------------------
    def scrub(self, value, path: str = ""):
        """Copie récursive d'une structure, secrets masqués et collectés."""
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                child = f"{path}.{key}" if path else str(key)
                if self._is_secret(str(key)) or _valeur_sensible(item):
                    # Un conteneur dont le nom est sensible (ex. `securityKeys`)
                    # est masqué en entier : ses valeurs internes le sont aussi.
                    self.add_secret(child, item)
                    out[key] = MASK if self.mode != "clear" else item
                elif self.redact_gps and GPS_KEY.match(str(key)) and not isinstance(item, (dict, list)):
                    out[key] = MASK
                else:
                    out[key] = self.scrub(item, child)
            return out
        if isinstance(value, list):
            return [self.scrub(item, f"{path}[{i}]") for i, item in enumerate(value)]
        if isinstance(value, str):
            return self.text(value)
        return value

    def text(self, value: str) -> str:
        """Applique les remplacements de confidentialité à du texte libre."""
        if not isinstance(value, str) or not value:
            return value
        for needle in self.extra:
            if needle and needle in value:
                value = value.replace(needle, MASK)
        if self.redact_names:
            for name in self.names:
                if name and name in value:
                    value = value.replace(name, MASK)
        return value

    def _is_secret(self, key: str) -> bool:
        return key.strip().lower() == "api" or bool(SECRET_KEY.search(key))

    # -- restitution -------------------------------------------------------
    def secrets_payload(self) -> dict | None:
        if self.mode == "masked" or not self.secrets:
            return None
        return dict(sorted(self.secrets.items()))
