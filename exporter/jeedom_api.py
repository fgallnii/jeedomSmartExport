"""Client JSON-RPC de l'API Jeedom."""
from __future__ import annotations

import itertools

import requests

ENDPOINT = "/core/api/jeeApi.php"


class JeedomApiError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class JeedomApi:
    def __init__(self, url: str, api_key: str, verify_tls: bool = True, timeout: int = 30):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.timeout = timeout
        self.session = requests.Session()
        self.session.verify = verify_tls
        self._ids = itertools.count(1)

    def call(self, method: str, params: dict | None = None):
        payload = {
            "jsonrpc": "2.0",
            "id": next(self._ids),
            "method": method,
            "params": {**(params or {}), "apikey": self.api_key},
        }
        try:
            response = self.session.post(
                self.base + ENDPOINT, json=payload, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise JeedomApiError(f"{method} : {exc}") from exc
        if response.status_code != 200:
            raise JeedomApiError(f"{method} : HTTP {response.status_code}", response.status_code)
        try:
            body = response.json()
        except ValueError as exc:
            raise JeedomApiError(f"{method} : réponse non JSON ({response.text[:200]})") from exc
        if "error" in body and body["error"]:
            err = body["error"]
            raise JeedomApiError(
                f"{method} : {err.get('message', err)}", err.get("code")
            )
        return body.get("result")

    def try_call(self, method: str, params: dict | None = None):
        """Retourne (ok, résultat|message d'erreur) — utilisé par la découverte."""
        try:
            return True, self.call(method, params)
        except JeedomApiError as exc:
            return False, str(exc)
