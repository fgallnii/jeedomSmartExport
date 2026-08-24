"""Client authentifié de Zwave-JS-UI.

Particularités de cette interface, établies en lisant le serveur embarqué dans
le plugin Jeedom (`plugins/zwavejs/resources/zwave-js-ui/server/app.js`) :

- la route de connexion est `POST /api/authenticate` (et non `/api/auth/login`) ;
  elle renvoie le JWT dans `user.token` et pose un cookie de session ;
- les routes REST en GET sont inatteignables de l'extérieur : un middleware sert
  le SPA avant elles. Tout passe donc par socket.io ;
- socket.io exige le JWT dans `handshake.auth.token` quand
  `gateway.authEnabled` est vrai ;
- les évènements entrants répondent par **callback d'acquittement** et non par un
  évènement émis : il faut appeler avec un argument (`call(event, {})`), sinon le
  serveur prend l'acquittement pour la charge utile et ne répond jamais.
"""
from __future__ import annotations

import requests


class ZwaveApiError(RuntimeError):
    pass


class ZwaveJsUiApi:
    def __init__(self, url: str, username: str = "", password: str = "",
                 timeout: int = 45, verify_tls: bool = True):
        self.base = (url or "").rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        self.session.verify = verify_tls
        self.token: str | None = None
        self._sio = None

    # -- cycle de vie ------------------------------------------------------
    def __enter__(self) -> "ZwaveJsUiApi":
        self.connect()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def login(self) -> str:
        if not (self.username and self.password):
            raise ZwaveApiError(
                "identifiants Zwave-JS-UI absents (zwave_js_ui.username / password)"
            )
        try:
            response = self.session.post(
                f"{self.base}/api/authenticate",
                json={"username": self.username, "password": self.password},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ZwaveApiError(f"connexion à {self.base} : {exc}") from exc
        if response.status_code != 200 or "json" not in (
            response.headers.get("content-type") or ""
        ):
            raise ZwaveApiError(
                f"/api/authenticate a répondu {response.status_code} "
                f"({response.headers.get('content-type')})"
            )
        body = response.json()
        if not body.get("success"):
            raise ZwaveApiError(
                f"authentification refusée : {body.get('message') or 'identifiants invalides'}"
            )
        token = (body.get("user") or {}).get("token") or body.get("token")
        if not token:
            raise ZwaveApiError("authentification acceptée mais aucun jeton retourné")
        self.token = token
        return token

    def connect(self) -> None:
        if self._sio is not None:
            return
        try:
            import socketio
        except ImportError as exc:  # pragma: no cover - dépendance déclarée
            raise ZwaveApiError("python-socketio est requis") from exc
        if self.token is None:
            self.login()
        client = socketio.Client(reconnection=False)
        try:
            client.connect(self.base, auth={"token": self.token}, wait_timeout=20)
        except Exception as exc:  # noqa: BLE001 - erreurs socket.io hétérogènes
            raise ZwaveApiError(f"socket.io refusé : {str(exc)[:160]}") from exc
        self._sio = client

    def close(self) -> None:
        if self._sio is not None:
            try:
                self._sio.disconnect()
            finally:
                self._sio = None

    # -- appels ------------------------------------------------------------
    def state(self) -> dict:
        """État complet : nœuds enrichis, infos contrôleur, état d'inclusion."""
        self.connect()
        result = self._sio.call("INITED", {}, timeout=self.timeout)
        if not isinstance(result, dict):
            raise ZwaveApiError(f"réponse INITED inattendue : {type(result).__name__}")
        return result

    def api(self, name: str, args: list | None = None, timeout: int | None = None) -> dict:
        """Appelle une API de la liste blanche du client Z-Wave."""
        self.connect()
        result = self._sio.call(
            "ZWAVE_API", {"api": name, "args": args or []},
            timeout=timeout or self.timeout,
        )
        if not isinstance(result, dict):
            return {"success": False, "message": f"réponse inattendue : {result!r}"}
        return result

    def backup_nvm(self, timeout: int = 300) -> dict:
        """Déclenche une sauvegarde NVM du contrôleur.

        Opération de lecture de la mémoire de la clé : la radio est indisponible
        pendant quelques secondes. Le fichier produit est déposé par Zwave-JS-UI
        dans `store/backups/nvm/`.
        """
        return self.api("backupNVMRaw", [], timeout=timeout)
