"""Chargement et accès à la configuration."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

DEFAULTS = {
    "jeedom": {"url": "", "api_key": "", "verify_tls": True,
               "install_path": "/var/www/html", "version": ""},
    "ssh": {"enabled": True, "mode": "auto", "host": "", "port": 22, "user": "root",
            "password": "", "key_file": "", "key_passphrase": "",
            "sudo": "auto", "sudo_password": ""},
    "database": {"host": "", "port": 3306, "name": "", "user": "", "password": "",
                 "dump_history": False, "history_tables": ["history", "historyArch"]},
    "zwave_js_ui": {"enabled": True, "url": "", "username": "", "password": "",
                    "docker_container": "", "store_path": "", "nvm_backup": True,
                    "nvm_max_age_days": 7, "nvm_validate": "auto"},
    "zigbee2mqtt": {"enabled": True, "url": "", "auth_token": "",
                    "docker_container": "", "data_path": "",
                    "base_topic": "zigbee2mqtt"},
    "mqtt": {"enabled": False, "config_paths": ["/etc/mosquitto"],
             "host": "", "port": 1883, "username": "", "password": ""},
    "filesystem": {"native_backup": True, "extra_paths": [], "exclude": []},
    "output": {"path": "./export", "layout": "timestamped", "keep_last": 5,
               "git_commit": False},
    "secrets": {"mode": "separate", "file": "secrets/secrets.yaml"},
    "privacy": {"redact_gps": False, "redact_names": False, "extra_redactions": []},
    "plugins": {"focus": [], "export_scenario_code": True},
    "llm": {"enabled": False, "provider": "anthropic", "api_key": "",
            "auth_token": "", "base_url": "", "aws_region": "", "aws_profile": "",
            "model": "claude-opus-5", "effort": "medium", "cache_dir": ".cache/llm",
            # Utiles au seul fournisseur « ollama » (modèle local).
            "num_ctx": 24576, "keep_alive": "30m"},
}


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    def __init__(self, data: dict, path: Path | None = None):
        self.data = data
        self.path = path

    @classmethod
    def load(cls, path: str | os.PathLike) -> "Config":
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(
                f"{path} introuvable. Copie config.example.yaml en config.yaml "
                f"et renseigne-le."
            )
        with path.open(encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or {}
        return cls(_merge(DEFAULTS, raw), path)

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return default if node in ("", None) else node

    def section(self, name: str) -> dict:
        return self.data.get(name, {}) or {}
