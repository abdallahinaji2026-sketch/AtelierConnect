#!/usr/bin/env python3
"""Fake ESP32/RC522 device for the AtelierConnect bridge.

Publishes five events on atelier/L01/event and prints the matching acks:
  1. a user badge scan
  2. a tool scan (checkout)
  3. the same tool scan again (return)
  4. an unknown tag
  5. a duplicate of event 2 (same device + id, must not create a movement)

Run seed.py and bridge.py first, then: python fake_device.py
"""

import json
import os
import queue
import sys
import time
import uuid

try:
    import paho.mqtt.client as mqtt
except ImportError:
    raise SystemExit("paho-mqtt is required: pip install paho-mqtt")

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USERNAME = os.environ.get("DEVICE_MQTT_USERNAME", "")
MQTT_PASSWORD = os.environ.get("DEVICE_MQTT_PASSWORD", "")
DEVICE = os.environ.get("DEVICE_ID", "L01")
EVENT_TOPIC = "atelier/%s/event" % DEVICE
ACK_TOPIC = "atelier/%s/ack" % DEVICE
ACK_TIMEOUT = float(os.environ.get("ACK_TIMEOUT", "5"))

USER_UID = "04A1B2C3"       # Alice Dupont, see seed.py
TOOL_UID = "04C3D4E5"       # Perceuse Bosch, see seed.py
UNKNOWN_UID = "04DEADBEEF"  # not in the database

acks = queue.Queue()
connected = False
subscribed = False


def make_client():
    client_id = "fake-device-%s" % os.getpid()
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    else:
        client = mqtt.Client(client_id=client_id)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    return client


def on_connect(client, userdata, flags, reason_code, properties=None):
    global connected
    rc = getattr(reason_code, "value", reason_code)
    if rc == 0:
        connected = True
        client.subscribe(ACK_TOPIC, qos=1)
    else:
        print("MQTT connection refused: %s" % reason_code, flush=True)


def on_subscribe(client, userdata, mid, reason_code_list, properties=None):
    global subscribed
    subscribed = True


def on_disconnect(client, userdata, *args):
    reason = args[1] if len(args) >= 2 else (args[0] if args else "?")
    print("MQTT disconnected: %s" % reason, flush=True)


def on_message(client, userdata, msg):
    try:
        acks.put(json.loads(msg.payload.decode("utf-8")))
    except Exception as exc:
        print("Bad ack on %s: %s (%r)" % (msg.topic, exc, msg.payload), flush=True)


def wait_for_ack(event_id):
    deadline = time.monotonic() + ACK_TIMEOUT
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            ack = acks.get(timeout=remaining)
        except queue.Empty:
            return None
        if ack.get("id") == event_id:
            return ack


def send(client, event_id, uid, label):
    payload = {"id": event_id, "uid": uid, "type": "scan",
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    print(
        "-> %-24s uid=%-10s id=%s" % (label, uid, event_id),
        flush=True,
    )
    client.publish(EVENT_TOPIC, json.dumps(payload), qos=1)

    ack = wait_for_ack(event_id)
    if ack is None:
        print(
            "   <- no ack after %.1fs (is bridge.py running?)" % ACK_TIMEOUT,
            flush=True,
        )
        return False
    print(
        "   <- status=%-11s name=%s"
        % (ack.get("status"), ack.get("name")),
        flush=True,
    )
    return True


def main():
    if not MQTT_USERNAME or not MQTT_PASSWORD:
        print("Set DEVICE_MQTT_USERNAME and DEVICE_MQTT_PASSWORD before running.", flush=True)
        return 1
    client = make_client()
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    print(
        "Fake device %s -> %s:%s (events: %s, acks: %s)"
        % (DEVICE, MQTT_HOST, MQTT_PORT, EVENT_TOPIC, ACK_TOPIC),
        flush=True,
    )
    try:
        client.connect(MQTT_HOST, MQTT_PORT, 60)
        client.loop_start()
    except Exception as exc:
        print("Cannot connect to MQTT broker: %s" % exc, flush=True)
        return 1

    deadline = time.monotonic() + 5
    while not connected and time.monotonic() < deadline:
        time.sleep(0.05)
    if not connected:
        print("MQTT connection timeout", flush=True)
        client.loop_stop()
        return 1

    deadline = time.monotonic() + 5
    while not subscribed and time.monotonic() < deadline:
        time.sleep(0.05)
    if not subscribed:
        print("MQTT subscription timeout", flush=True)
        client.disconnect()
        client.loop_stop()
        return 1

    run = uuid.uuid4().hex[:8]
    events = [
        ("%s-01" % run, USER_UID, "user badge"),
        ("%s-02" % run, TOOL_UID, "tool scan (checkout)"),
        ("%s-03" % run, TOOL_UID, "tool scan (return)"),
        ("%s-04" % run, UNKNOWN_UID, "unknown tag"),
        ("%s-02" % run, TOOL_UID, "duplicate checkout id"),
    ]

    ok = 0
    try:
        for event_id, uid, label in events:
            if send(client, event_id, uid, label):
                ok += 1
            time.sleep(0.2)
    finally:
        client.disconnect()
        client.loop_stop()

    print(
        "\n%d/%d acks received%s"
        % (ok, len(events), "" if ok == len(events) else " (check the bridge log)"),
        flush=True,
    )
    return 0 if ok == len(events) else 1


if __name__ == "__main__":
    sys.exit(main())
