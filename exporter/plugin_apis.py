"""Sondes HTTP pour Zwave-JS-UI et Zigbee2MQTT.

Constat de terrain (Jeedom 4.6, plugins `zwavejs` et `z2m`) : ces deux services
sont embarqués dans les plugins, pas dans des containers, et n'exposent **pas**
d'API REST — Zwave-JS-UI renvoie son SPA sur tous les chemins et dialogue en
socket.io, Zigbee2MQTT passe par MQTT. Ces sondes servent donc à confirmer la
présence des services et le canal réellement utilisable, pas à collecter.
"""
from __future__ import annotations

import hashlib

import requests


class HttpService:
    name = "service"
    candidates: tuple[str, ...] = ()

    def __init__(self, url: str, timeout: int = 20, verify_tls: bool = True):
        self.base = (url or "").rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.verify = verify_tls

    def request(self, path: str, method: str = "GET", **kwargs):
        url = self.base + path if path.startswith("/") else f"{self.base}/{path}"
        kwargs.setdefault("timeout", self.timeout)
        return self.session.request(method, url, **kwargs)

    def probe(self) -> dict:
        report = {"service": self.name, "url": self.base, "reachable": False,
                  "titre": None, "endpoints": {}, "error": None}
        try:
            root = self.request("/")
        except requests.RequestException as exc:
            report["error"] = str(exc)
            return report
        report["reachable"] = True
        report["root_status"] = root.status_code
        report["titre"] = _title(root.text)
        root_digest = _digest(root.content)

        for path in self.candidates:
            try:
                response = self.request(path)
            except requests.RequestException as exc:
                report["endpoints"][path] = {"error": str(exc)[:120]}
                continue
            content_type = response.headers.get("content-type", "")
            entry = {"status": response.status_code, "content_type": content_type}
            if _digest(response.content) == root_digest:
                # Même corps que la racine : route inexistante servie par le SPA.
                entry["spa_fallback"] = True
            elif response.ok and "json" in content_type:
                entry["json"] = True
            report["endpoints"][path] = entry
        report["api_rest_utilisable"] = any(
            e.get("json") for e in report["endpoints"].values()
        )
        return report


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload or b"").hexdigest()


def _title(html: str) -> str | None:
    lowered = (html or "").lower()
    start = lowered.find("<title>")
    if start == -1:
        return None
    end = lowered.find("</title>", start)
    return html[start + 7:end].strip()[:80] if end != -1 else None


class ZwaveJsUi(HttpService):
    name = "zwave-js-ui"
    candidates = ("/health", "/api/settings", "/api/nodes", "/api/store")

    def __init__(self, url, username="", password="", **kwargs):
        super().__init__(url, **kwargs)
        self.username = username
        self.password = password

    def probe(self) -> dict:
        report = super().probe()
        if report.get("reachable"):
            report["socketio"] = self._probe_socketio()
        return report

    def _probe_socketio(self) -> dict:
        """Vérifie le canal socket.io, seul moyen de piloter Zwave-JS-UI."""
        result = {"handshake": False, "namespace": False, "auth_requise": None}
        try:
            response = self.request("/socket.io/?EIO=4&transport=polling")
        except requests.RequestException as exc:
            result["erreur"] = str(exc)[:140]
            return result
        result["handshake"] = response.ok and '"sid"' in response.text
        if not result["handshake"]:
            return result
        try:
            import socketio
        except ImportError:
            result["erreur"] = "python-socketio absent"
            return result
        client = socketio.Client()
        auth = ({"token": self.password} if self.password else None)
        try:
            client.connect(self.base, wait_timeout=10, auth=auth)
            result["namespace"] = True
            client.disconnect()
        except Exception as exc:  # noqa: BLE001 - diagnostic, pas de propagation
            result["erreur_namespace"] = str(exc)[:160]
            result["auth_requise"] = True
        return result


class Zigbee2Mqtt(HttpService):
    name = "zigbee2mqtt"
    # Le frontend dialogue en WebSocket ; les données passent par MQTT.
    candidates = ("/api", "/manifest.json")

    def __init__(self, url, auth_token="", **kwargs):
        super().__init__(url, **kwargs)
        self.auth_token = auth_token
        if auth_token:
            self.session.headers["Authorization"] = f"Bearer {auth_token}"
