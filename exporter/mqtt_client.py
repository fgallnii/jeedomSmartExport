"""Collecte des messages retenus sur le broker MQTT.

Zigbee2MQTT publie l'intégralité de son état sous forme de topics retenus
(`bridge/info`, `bridge/devices`, état de chaque équipement) : une simple
souscription suffit à récupérer la configuration réelle du réseau Zigbee.
"""
from __future__ import annotations

import time

import paho.mqtt.client as mqtt


class MqttError(RuntimeError):
    pass


class MqttCollector:
    def __init__(self, host: str, port: int = 1883, username: str = "",
                 password: str = "", client_id: str = "jeedomsmartexport"):
        self.host = host
        self.port = int(port or 1883)
        self.username = username
        self.password = password
        self.client_id = client_id

    def collect(self, filters: list[str], settle: float = 2.0,
                timeout: float = 20.0) -> dict[str, bytes]:
        """Souscrit aux filtres et retourne les messages reçus.

        S'arrête `settle` secondes après le dernier message reçu, ou au bout de
        `timeout` secondes au total.
        """
        messages: dict[str, bytes] = {}
        state = {"last": time.monotonic(), "connected": False, "rc": None}

        def on_connect(client, _userdata, _flags, reason_code, _properties=None):
            state["rc"] = reason_code
            if getattr(reason_code, "is_failure", False) or (
                isinstance(reason_code, int) and reason_code != 0
            ):
                return
            state["connected"] = True
            for topic_filter in filters:
                client.subscribe(topic_filter, qos=0)

        def on_message(_client, _userdata, message):
            messages[message.topic] = message.payload
            state["last"] = time.monotonic()

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.client_id)
        if self.username:
            client.username_pw_set(self.username, self.password or None)
        client.on_connect = on_connect
        client.on_message = on_message
        try:
            client.connect(self.host, self.port, keepalive=30)
        except OSError as exc:
            raise MqttError(f"connexion MQTT {self.host}:{self.port} : {exc}") from exc

        client.loop_start()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                time.sleep(0.25)
                if state["connected"] and messages and (
                    time.monotonic() - state["last"] > settle
                ):
                    break
        finally:
            client.loop_stop()
            client.disconnect()

        if not state["connected"]:
            raise MqttError(
                f"broker MQTT joignable mais connexion refusée (rc={state['rc']}) — "
                f"identifiants requis ?"
            )
        return messages
