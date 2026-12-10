"""MQTT link used by the dashboard for the simulator and admin actions.

The dashboard never writes to SQLite.  It publishes exactly what a reader
(or an admin client) would publish, and the bridge does the write.  This
keeps a single writer and lets the demo run without the ESP32.
"""
import json
import os
import threading
import time
import uuid

try:
    import paho.mqtt.client as mqtt
except ImportError:  # dashboard still works read-only without paho
    mqtt = None

SIM_DEVICE = os.environ.get("SIM_DEVICE", "SIM")
ADMIN_TOPIC = "atelier/admin/cmd"
ADMIN_ACK_TOPIC = "atelier/admin/ack"
STATUS_TOPIC = "atelier/bridge/status"


class MqttLink:
    def __init__(self, host, port, username, password, admin_token):
        if not host or not username or len(password) < 16:
            raise ValueError("Valid broker host and strong dashboard MQTT credentials are required")
        if len(admin_token) < 32:
            raise ValueError("ATELIER_ADMIN_TOKEN must contain at least 32 characters")
        if not 1 <= int(port) <= 65535:
            raise ValueError("MQTT port must be between 1 and 65535")
        self.host = host
        self.port = int(port)
        self.admin_token = admin_token
        self.connected = False
        self.bridge_status = None
        self._acks = {}
        self._cv = threading.Condition()
        self.client = None
        if mqtt is None:
            return
        cid = "atelier-dashboard-%s" % uuid.uuid4().hex[:8]
        if hasattr(mqtt, "CallbackAPIVersion"):
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        else:
            self.client = mqtt.Client(client_id=cid)
        self.client.username_pw_set(username, password)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)
        try:
            self.client.connect_async(self.host, self.port, 30)
            self.client.loop_start()
        except Exception:
            pass

    # paho callbacks ---------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "value", reason_code) == 0:
            self.connected = True
            client.subscribe([(ADMIN_ACK_TOPIC, 1), (STATUS_TOPIC, 1),
                              ("atelier/%s/ack" % SIM_DEVICE, 1)])

    def _on_disconnect(self, client, userdata, *args):
        self.connected = False

    def _on_message(self, client, userdata, msg):
        text = msg.payload.decode("utf-8", errors="replace")
        if msg.topic == STATUS_TOPIC:
            self.bridge_status = text
            return
        try:
            data = json.loads(text)
        except ValueError:
            return
        with self._cv:
            self._acks[(msg.topic, str(data.get("id", "")))] = data
            self._cv.notify_all()

    # requests ---------------------------------------------------------------
    def _request(self, topic, ack_topic, payload, timeout):
        if self.client is None:
            return {"ok": False, "status": "error", "message": "paho-mqtt non installé"}
        if not self.connected:
            return {"ok": False, "status": "error",
                    "message": "broker MQTT injoignable (%s:%s)" % (self.host, self.port)}
        key = (ack_topic, str(payload["id"]))
        with self._cv:
            self._acks.pop(key, None)
        self.client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)
        deadline = time.time() + timeout
        with self._cv:
            while key not in self._acks:
                left = deadline - time.time()
                if left <= 0:
                    return {"ok": False, "status": "timeout",
                            "message": "pas de réponse du bridge (est-il lancé ?)"}
                self._cv.wait(left)
            return self._acks.pop(key)

    def scan(self, uid, msg_id=None, timeout=3.0):
        """Publish a reader scan as device SIM. Returns the bridge ack."""
        payload = {"id": msg_id or uuid.uuid4().hex[:12], "uid": uid, "type": "scan",
                   "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        ack = self._request("atelier/%s/event" % SIM_DEVICE, "atelier/%s/ack" % SIM_DEVICE,
                            payload, timeout)
        ack.setdefault("ok", ack.get("status") == "ok")
        ack["id"] = payload["id"]
        return ack

    def admin(self, action, timeout=4.0, **fields):
        payload = dict(fields, id=uuid.uuid4().hex[:12], action=action, token=self.admin_token)
        return self._request(ADMIN_TOPIC, ADMIN_ACK_TOPIC, payload, timeout)
