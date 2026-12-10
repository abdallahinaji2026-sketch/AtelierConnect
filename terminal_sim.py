#!/usr/bin/env python3
"""Interactive ESP32 + RC522 firmware simulator for AtelierConnect."""
import json
import os
import queue
import sys
import time
import uuid

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

try:
    import paho.mqtt.client as mqtt
except ImportError:
    raise SystemExit("paho-mqtt is required: pip install paho-mqtt")

# --- Configuration (env vars) ---
DEVICE = os.environ.get("DEVICE_NAME", os.environ.get("DEVICE_ID", "esp32-01"))
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USERNAME = os.environ.get("DEVICE_MQTT_USERNAME", "")
MQTT_PASSWORD = os.environ.get("DEVICE_MQTT_PASSWORD", "")
EVENT_TOPIC = "atelier/%s/event" % DEVICE
ACK_TOPIC = "atelier/%s/ack" % DEVICE

# --- Seed demo tags (raw UIDs) ---
try:
    import seed

    DEMO_TAGS = []
    for _uid, nom, _role in []:  # placeholder, replaced below
        pass
    DEMO_TAGS = []
    for _user_id, nom, uid, _role in seed.USERS:
        DEMO_TAGS.append((nom, seed.normalize_uid(uid)))
    for _tool_id, _ref, designation, tag_uid, _loc in seed.TOOLS:
        DEMO_TAGS.append((designation, seed.normalize_uid(tag_uid)))
except Exception:
    DEMO_TAGS = [
        ("Alice Dupont", "04A1B2C3"),
        ("Bob Martin", "04B2C3D4"),
        ("Perceuse Bosch", "04C3D4E5"),
        ("Clé dynamométrique", "04D4E5F6"),
        ("Multimètre Fluke", "04E5F6A7"),
    ]

acks = queue.Queue()
boot_tag = uuid.uuid4().hex[:8]
counter = 0
last_uid = None
last_scan_time = 0.0


def make_client():
    cid = "terminal-sim-%s" % os.getpid()
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
    else:
        client = mqtt.Client(client_id=cid)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    return client


def on_message(client, userdata, msg):
    try:
        acks.put(json.loads(msg.payload.decode("utf-8")))
    except Exception:
        pass


def wait_for_ack(event_id, timeout=3.0):
    deadline = time.monotonic() + timeout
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


def led_ok():
    print("LED: 1 long blink  (OK)")


def led_error():
    print("LED: 3 fast blinks  (unknown/error)")


def led_noack():
    print("LED: 5 blinks  (no ack)")


def do_scan(uid):
    global counter, last_uid, last_scan_time
    uid = str(uid).strip().upper()
    if not uid:
        return

    now = time.monotonic()
    if uid == last_uid and (now - last_scan_time) < 2.0:
        print("Debounced: same UID within 2 s, ignored.")
        return
    last_uid = uid
    last_scan_time = now

    counter += 1
    event_id = "%s-%d" % (boot_tag, counter)
    payload = {"id": event_id, "uid": uid, "type": "scan",
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    print("-> scan uid=%s id=%s" % (uid, event_id))

    ack = None
    for attempt in range(4):  # initial + up to 3 retries
        if attempt > 0:
            print("   retry %d/3..." % attempt)
        client.publish(EVENT_TOPIC, json.dumps(payload), qos=1)
        ack = wait_for_ack(event_id, 3.0)
        if ack is not None:
            break

    if ack is None:
        led_noack()
        print("   <- no ack after retries")
        return

    status = ack.get("status")
    name = ack.get("name", "")
    print("   <- status=%s name=%s" % (status, name))
    if status == "ok":
        led_ok()
    else:
        led_error()


def show_menu():
    print()
    print("Seeded tags (pick by number):")
    for i, (name, uid) in enumerate(DEMO_TAGS, 1):
        print("  %d. %-22s %s" % (i, name, uid))
    print("Or type a UID directly. Commands: list, q (quit)")


def main():
    if not MQTT_USERNAME or not MQTT_PASSWORD:
        print("Set DEVICE_MQTT_USERNAME and DEVICE_MQTT_PASSWORD before running.")
        return 1
    global client
    client = make_client()
    client.on_message = on_message
    try:
        client.connect(MQTT_HOST, MQTT_PORT, 60)
    except Exception as exc:
        print("Cannot connect to MQTT broker %s:%s: %s" % (MQTT_HOST, MQTT_PORT, exc))
        return 1
    client.loop_start()
    client.subscribe(ACK_TOPIC, qos=1)
    time.sleep(0.5)

    print("Terminal sim: device=%s broker=%s:%s boot=%s"
          % (DEVICE, MQTT_HOST, MQTT_PORT, boot_tag))
    show_menu()

    try:
        while True:
            try:
                line = input("scan> ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line.lower() in ("q", "quit", "exit"):
                break
            if line.lower() == "list":
                show_menu()
                continue
            if line.isdigit():
                idx = int(line)
                if 1 <= idx <= len(DEMO_TAGS):
                    do_scan(DEMO_TAGS[idx - 1][1])
                else:
                    print("Invalid number.")
                continue
            do_scan(line)
    except KeyboardInterrupt:
        print()
    finally:
        client.disconnect()
        client.loop_stop()
        print("Bye.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
