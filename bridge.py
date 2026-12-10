#!/usr/bin/env python3
"""AtelierConnect MQTT -> SQLite bridge.

Topic   : atelier/+/event
Payload : {"id": "<device event id>", "uid": "04A1B2C3", "type": "scan",
           "ts": "2026-12-06T14:31:02Z"}          # ts optional (ESP32 NTP clock)
Ack     : atelier/<device>/ack
          {"id": "<same id>", "status": "ok|unknown_tag|error", "name": "..."}

Admin   : atelier/admin/cmd -> atelier/admin/ack
          {"id": "...", "token": "...", "action": "add_user|set_user_active|
           add_tool|set_tool_state|reset_demo", ...}
          The dashboard never writes to the database: admin actions are sent
          here so the bridge stays the single writer.
Status  : atelier/bridge/status (retained, "offline" via MQTT last will) and
          bridge_status.json (heartbeat + counters read by the dashboard).
Device status: atelier/<device>/status (retained JSON, "offline" via MQTT last will),
               also included per device in bridge_status.json.

The existing EVENEMENT table has no `type` or `result` columns, so:
  - the event type is encoded as a prefix in event_id (e.g. SCAN|L01|abc123);
  - the result is stored in code_erreur (NULL = ok, unknown_tag, ...);
  - the device is source_id and the UID is SHA-256 hashed in uid_hash.

Tool movements use the only valid tool movement type in MOUVEMENT:
DÉPLACEMENT_OUTIL.  The direction (checkout/return) is visible in the OUTIL.etat
transition and in the console log.
"""

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import paho.mqtt.client as mqtt
except ImportError:
    raise SystemExit("paho-mqtt is required: pip install paho-mqtt")

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("ATELIER_DB", ROOT / "db" / "atelier.db"))
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_KEEPALIVE = int(os.environ.get("MQTT_KEEPALIVE", "60"))
MQTT_TOPIC = os.environ.get("MQTT_TOPIC", "atelier/+/event")
RECENT_USER_SECONDS = int(os.environ.get("RECENT_USER_SECONDS", "60"))
MQTT_USERNAME = os.environ.get("BRIDGE_MQTT_USERNAME", "")
MQTT_PASSWORD = os.environ.get("BRIDGE_MQTT_PASSWORD", "")

TOOL_MOVEMENT_TYPE = "DÉPLACEMENT_OUTIL"
TOOL_STATUS_IN = "au_coffre"
TOOL_STATUS_OUT = "sorti"
TOOL_STATUS_ARCHIVED = "archivé"

ADMIN_TOPIC = "atelier/admin/cmd"
ADMIN_ACK_TOPIC = "atelier/admin/ack"
ADMIN_TOKEN = os.environ.get("ATELIER_ADMIN_TOKEN", "")
ALLOW_DEMO_RESET = os.environ.get("ALLOW_DEMO_RESET", "").casefold() == "true"
STATUS_TOPIC = "atelier/bridge/status"
DEVICE_STATUS_TOPIC = "atelier/+/status"
STATUS_FILE = Path(os.environ.get("BRIDGE_STATUS_FILE", ROOT / "bridge_status.json"))
HEARTBEAT_SECONDS = 5
MAX_DEVICE_QUEUE_SIZE = 200
MAX_DEVICE_CLOCK_AHEAD = 300            # s: reject device timestamps in the future
MAX_DEVICE_BUFFER_AGE = 30 * 24 * 3600  # s: offline buffer replays up to 30 days
MAX_DEVICE_AGE_SECONDS = 7 * 24 * 3600

STATS_LOCK = threading.Lock()
DEVICE_STATUS_LOCK = threading.Lock()
STATUS_WRITE_LOCK = threading.Lock()
DEVICE_STATUS = {}
STATS = {
    "started": None,
    "mqtt_connected": False,
    "messages": 0,
    "accepted": 0,
    "refused": 0,
    "duplicates": 0,
    "invalid": 0,
    "admin_commands": 0,
    "last_message": None,
}


def bump(key, n=1):
    with STATS_LOCK:
        STATS[key] = STATS.get(key, 0) + n

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("bridge")


def normalize_uid(uid):
    """Upper-case a UID and remove common separators (spaces, ':', '-')."""
    text = str(uid).strip().upper()
    text = "".join(ch for ch in text if ch not in " \t\r\n:-")
    return text[2:] if text.startswith("0X") else text


def uid_hash(uid):
    return hashlib.sha256(normalize_uid(uid).encode("utf-8")).hexdigest()


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def check_database():
    """Fail fast at startup with a useful message, not per message."""
    if not DB_PATH.exists():
        log.error("Database not found: %s (run: python seed.py)", DB_PATH)
        return False
    try:
        with closing(db_connect()) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            required = {
                "ROLE",
                "UTILISATEUR",
                "ARTICLE",
                "EMPLACEMENT",
                "EVENEMENT",
                "MOUVEMENT",
            }
            missing = required - tables
            if missing:
                log.error(
                    "Database is missing tables: %s (run: python seed.py)",
                    ", ".join(sorted(missing)),
                )
                return False
            if "OUTIL" not in tables:
                log.warning(
                    "OUTIL table is missing: tool scans will be unknown_tag. "
                    "Run python seed.py to add it."
                )
    except sqlite3.Error as exc:
        log.error("Cannot open database %s: %s", DB_PATH, exc)
        return False
    return True


def find_user(conn, uid):
    return conn.execute(
        "SELECT u.user_id, u.nom, u.actif, r.permissions"
        "  FROM UTILISATEUR u LEFT JOIN ROLE r ON r.role_id = u.role_id"
        " WHERE u.badge_uid_hash = ?",
        (uid_hash(uid),),
    ).fetchone()


def find_tool(conn, uid):
    try:
        return conn.execute(
            "SELECT o.outil_id, o.article_id, o.tag_uid, o.emplacement_id, o.etat,"
            "       a.designation, a.reference"
            "  FROM OUTIL o JOIN ARTICLE a ON a.article_id = o.article_id"
            " WHERE o.tag_uid = ?",
            (normalize_uid(uid),),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            log.warning("OUTIL table missing; treating %s as unknown", uid)
            return None
        raise


def lookup_name(conn, uid):
    user = find_user(conn, uid)
    if user is not None:
        return user["nom"]
    tool = find_tool(conn, uid)
    if tool is not None:
        return tool["designation"]
    return ""


def recent_user(conn):
    """Latest valid user badge scan within the window, read from the journal.

    Reading EVENEMENT (instead of keeping state in memory) means the window
    survives a bridge restart and works with several bridge processes.
    """
    cutoff = (
        datetime.now(timezone.utc) - timedelta(seconds=RECENT_USER_SECONDS)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    return conn.execute(
        "SELECT u.user_id, u.nom, r.permissions"
        "  FROM EVENEMENT e"
        "  JOIN UTILISATEUR u ON u.badge_uid_hash = e.uid_hash"
        "  LEFT JOIN ROLE r ON r.role_id = u.role_id"
        " WHERE e.date_reception >= ? AND e.code_erreur IS NULL AND u.actif = 1"
        " ORDER BY e.date_reception DESC, e.event_id DESC"
        " LIMIT 1",
        (cutoff,),
    ).fetchone()


def status_from_code(code):
    if code is None:
        return "ok"
    if code == "unknown_tag":
        return "unknown_tag"
    return "error"


def make_event_id(device, event_type, msg_id):
    kind = re.sub(r"[^A-Za-z0-9_-]", "", str(event_type)).upper() or "SCAN"
    return "%s|%s|%s" % (kind, device, msg_id)


def parse_device_ts(value):
    """Validate the optional device timestamp; return an ISO UTC string or None.

    A valid one becomes date_acquisition (source_temps = 'NTP'), so the gap to
    date_reception measures scan latency and shows offline-buffer replays.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        log.warning("Ignoring unparsable device timestamp %r", value)
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - dt).total_seconds()
    if age < -MAX_DEVICE_CLOCK_AHEAD or age > MAX_DEVICE_BUFFER_AGE:
        log.warning("Ignoring out-of-range device timestamp %r (age %.0f s)", value, age)
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_age_s(value):
    """Accept only a finite JSON number from 0 through seven days."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if value is not None:
            log.warning("Ignoring invalid device age_s %r", value)
        return None
    try:
        age = float(value)
    except OverflowError:
        log.warning("Ignoring out-of-range device age_s %r", value)
        return None
    if not math.isfinite(age) or age < 0 or age > MAX_DEVICE_AGE_SECONDS:
        log.warning("Ignoring out-of-range device age_s %r", value)
        return None
    return age


def acquired_from_age_s(age_s, received_at):
    """Reconstruct scan time from bridge receive time and device elapsed time."""
    received = datetime.strptime(received_at, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )
    return (received - timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


def insert_event(
    conn, event_id, device, uid, code_erreur, now, acquired=None, source_temps=None
):
    conn.execute(
        "INSERT INTO EVENEMENT"
        " (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,"
        "  date_acquisition, source_temps, date_reception, code_erreur)"
        " VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?)",
        (
            event_id,
            device,
            uid_hash(uid),
            acquired or now,
            source_temps or ("NTP" if acquired else "local"),
            now,
            code_erreur,
        ),
    )


def insert_tool_movement(conn, event_id, user_id, tool, now):
    emplacement_id = tool["emplacement_id"]
    if emplacement_id is None:
        row = conn.execute(
            "SELECT emplacement_id FROM EMPLACEMENT"
            " WHERE type IN ('COFFRE','ZONE')"
            " ORDER BY CASE type WHEN 'COFFRE' THEN 0 ELSE 1 END, emplacement_id"
            " LIMIT 1"
        ).fetchone()
        if row is None:
            raise RuntimeError("no COFFRE or ZONE location for tool movement")
        emplacement_id = row["emplacement_id"]

    conn.execute(
        "INSERT INTO MOUVEMENT"
        " (event_id, type, user_id, emplacement_id, article_id,"
        "  quantite, statut, corrige_id, date_mouvement)"
        " VALUES (?, ?, ?, ?, ?, NULL, 'CONFIRMÉ', NULL, ?)",
        (
            event_id,
            TOOL_MOVEMENT_TYPE,
            user_id,
            emplacement_id,
            tool["article_id"],
            now,
        ),
    )


def process_event(conn, device, msg_id, uid, event_type, acquired=None, age_s=None):
    """Process one event. Return (ack_status, display_name, duplicate)."""
    event_id = make_event_id(device, event_type, msg_id)

    existing = conn.execute(
        "SELECT code_erreur FROM EVENEMENT WHERE event_id = ?", (event_id,)
    ).fetchone()
    if existing is not None:
        # Same device + id: no side effect, but the ack must still be sent.
        return status_from_code(existing["code_erreur"]), lookup_name(conn, uid), True

    now = utc_now()
    if age_s is not None:
        acquired = acquired_from_age_s(age_s, now)
    movement_time = acquired if age_s is not None else now

    def record_event(code_erreur):
        insert_event(
            conn,
            event_id,
            device,
            uid,
            code_erreur,
            now,
            acquired,
            "local" if age_s is not None else None,
        )

    user = find_user(conn, uid)
    if user is not None:
        if user["actif"] == 0:
            with conn:
                record_event("badge_revoked")
            log.warning("Revoked badge %s (%s)", uid, user["nom"])
            return "error", user["nom"], False
        with conn:
            record_event(None)
        return "ok", user["nom"], False

    tool = find_tool(conn, uid)
    if tool is not None and tool["etat"] == TOOL_STATUS_ARCHIVED:
        with conn:
            record_event("tool_unavailable")
        log.warning("Tool %s is out of service; scan refused", tool["designation"])
        return "error", tool["designation"], False
    if tool is not None:
        recent = recent_user(conn)
        if recent is not None and tool["etat"] in (TOOL_STATUS_IN, TOOL_STATUS_OUT):
            required_permission = (
                "SORTIE" if tool["etat"] == TOOL_STATUS_IN else "RETOUR"
            )
            permissions = {
                permission.strip().upper()
                for permission in str(recent["permissions"] or "").split(",")
            }
            if required_permission not in permissions:
                with conn:
                    record_event("permission_refusee")
                log.warning(
                    "Tool %s: %s refused for %s (role lacks %s)",
                    tool["designation"],
                    "checkout" if required_permission == "SORTIE" else "return",
                    recent["nom"],
                    required_permission,
                )
                return "error", tool["designation"], False

            new_status = (
                TOOL_STATUS_OUT
                if tool["etat"] == TOOL_STATUS_IN
                else TOOL_STATUS_IN
            )
            direction = "checkout" if new_status == TOOL_STATUS_OUT else "return"
            try:
                with conn:
                    record_event(None)
                    insert_tool_movement(
                        conn, event_id, recent["user_id"], tool, movement_time
                    )
                    conn.execute(
                        "UPDATE OUTIL SET etat = ? WHERE outil_id = ?",
                        (new_status, tool["outil_id"]),
                    )
                log.info(
                    "Tool %s: %s by %s (event %s)",
                    tool["designation"],
                    direction,
                    recent["nom"],
                    event_id,
                )
                return "ok", tool["designation"], False
            except Exception:
                log.exception("Could not record tool movement for %s", event_id)
                try:
                    with conn:
                        record_event("movement_error")
                except Exception:
                    log.exception("Could not log failed event %s", event_id)
                return "error", tool["designation"], False

        if recent is None:
            log.info("Tool %s scanned without a recent user badge", tool["designation"])
        else:
            log.warning(
                "Tool %s has unexpected state %r",
                tool["designation"],
                tool["etat"],
            )
        with conn:
            record_event(None)
        return "ok", tool["designation"], False

    with conn:
        record_event("unknown_tag")
    return "unknown_tag", "", False


def publish_ack(client, device, msg_id, status, name):
    topic = "atelier/%s/ack" % device
    payload = json.dumps(
        {"id": msg_id, "status": status, "name": name}, ensure_ascii=False
    )
    info = client.publish(topic, payload, qos=1, retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        log.warning("Ack publish to %s failed: rc=%s", topic, info.rc)
    else:
        log.info("TX %s %s", topic, payload)


def device_from_topic(topic):
    parts = topic.split("/")
    if len(parts) == 3 and parts[0] == "atelier" and parts[2] == "event":
        return parts[1] or None
    return None


def device_from_status_topic(topic):
    parts = topic.split("/")
    if (
        len(parts) == 3
        and parts[0] == "atelier"
        and parts[1] != "bridge"
        and parts[2] == "status"
    ):
        return parts[1] or None
    return None


def handle_device_status(msg):
    device = device_from_status_topic(msg.topic)
    if device is None:
        log.warning("Ignoring message on unexpected device status topic %r", msg.topic)
        return

    raw = msg.payload.decode("utf-8", errors="replace").strip()
    received_at = utc_now()
    if raw.casefold() == "offline":
        with DEVICE_STATUS_LOCK:
            status = dict(DEVICE_STATUS.get(device, {}))
            status.update({"device": device, "online": False, "last_seen": received_at})
            DEVICE_STATUS[device] = status
        log.warning("Device %s reported offline", device)
        write_status()
        return

    try:
        payload = json.loads(raw)
    except ValueError:
        log.warning("Ignoring invalid status JSON from device %s", device)
        return
    if not isinstance(payload, dict):
        log.warning("Ignoring non-object status payload from device %s", device)
        return

    uptime = payload.get("uptime_s")
    rssi = payload.get("rssi")
    queue_size = payload.get("queue")
    firmware = payload.get("fw")
    if (
        isinstance(uptime, bool)
        or not isinstance(uptime, int)
        or uptime < 0
        or isinstance(rssi, bool)
        or not isinstance(rssi, int)
        or not -127 <= rssi <= 0
        or isinstance(queue_size, bool)
        or not isinstance(queue_size, int)
        or not 0 <= queue_size <= MAX_DEVICE_QUEUE_SIZE
        or not isinstance(firmware, str)
        or not firmware.strip()
        or len(firmware) > 32
    ):
        log.warning("Ignoring invalid status fields from device %s", device)
        return

    status = {
        "device": device,
        "online": True,
        "last_seen": received_at,
        "uptime_s": uptime,
        "rssi": rssi,
        "queue": queue_size,
        "fw": firmware.strip(),
    }
    with DEVICE_STATUS_LOCK:
        DEVICE_STATUS[device] = status
    write_status()


def handle_message(client, msg):
    """Never let an exception escape into paho's network loop."""
    device = device_from_topic(msg.topic)
    msg_id = ""
    try:
        if device is None:
            log.warning("Ignoring message on unexpected topic %r", msg.topic)
            return

        raw = msg.payload.decode("utf-8", errors="replace")
        log.info("RX %s %s", msg.topic, raw)

        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("payload is not a JSON object")

        raw_id = payload.get("id")
        raw_uid = payload.get("uid")
        if raw_id is None:
            raise ValueError("missing id")
        if raw_uid is None:
            raise ValueError("missing uid")
        msg_id = str(raw_id).strip()
        uid = normalize_uid(raw_uid)
        raw_type = payload.get("type")
        event_type = "scan" if raw_type is None else (str(raw_type).strip() or "scan")
        if not msg_id:
            raise ValueError("missing id")
        if not uid:
            raise ValueError("missing uid")
        acquired = parse_device_ts(payload.get("ts"))
        age_s = parse_age_s(payload.get("age_s"))

        with closing(db_connect()) as conn:
            status, name, duplicate = process_event(
                conn, device, msg_id, uid, event_type, acquired, age_s
            )

        bump("duplicates" if duplicate else ("accepted" if status == "ok" else "refused"))
        if duplicate:
            log.info(
                "Duplicate event %s ignored; ack resent",
                make_event_id(device, event_type, msg_id),
            )
        else:
            log.info("%s uid=%s -> %s %s", device, uid, status, name)
        publish_ack(client, device, msg_id, status, name)
    except Exception as exc:
        bump("invalid")
        if isinstance(exc, ValueError):
            log.error("Invalid message on %s: %s", getattr(msg, "topic", "?"), exc)
        else:
            log.exception("Message failed on %s: %s", getattr(msg, "topic", "?"), exc)
        if device is not None:
            try:
                publish_ack(client, device, msg_id, "error", "")
            except Exception:
                log.exception("Could not publish error ack")


# --------------------------------------------------------------------------- admin

def _require(cmd, *keys):
    for key in keys:
        value = cmd.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError("champ manquant : %s" % key)


def _uid_in_use(conn, uid):
    if find_user(conn, uid) is not None:
        return "badge déjà attribué à une personne"
    if find_tool(conn, uid) is not None:
        return "tag déjà attribué à un outil"
    return None


def run_admin_command(conn, cmd):
    """Apply one admin command. Return a human-readable result message."""
    action = cmd.get("action")
    if action == "add_user":
        _require(cmd, "nom", "uid", "role_id")
        clash = _uid_in_use(conn, cmd["uid"])
        if clash:
            raise ValueError(clash)
        with conn:
            conn.execute(
                "INSERT INTO UTILISATEUR (nom, badge_uid_hash, role_id, actif) VALUES (?, ?, ?, 1)",
                (str(cmd["nom"]).strip(), uid_hash(cmd["uid"]), int(cmd["role_id"])),
            )
        return "Personne ajoutée : %s" % cmd["nom"]

    if action == "set_user_active":
        _require(cmd, "user_id", "actif")
        actif = 1 if cmd["actif"] else 0
        with conn:
            cur = conn.execute("UPDATE UTILISATEUR SET actif = ? WHERE user_id = ?",
                               (actif, int(cmd["user_id"])))
        if cur.rowcount != 1:
            raise ValueError("personne introuvable")
        return "Badge %s" % ("réactivé" if actif else "révoqué")

    if action == "add_tool":
        _require(cmd, "designation", "reference", "uid")
        uid = normalize_uid(cmd["uid"])
        clash = _uid_in_use(conn, uid)
        if clash:
            raise ValueError(clash)
        loc = conn.execute(
            "SELECT emplacement_id FROM EMPLACEMENT WHERE type = 'COFFRE'"
            " ORDER BY emplacement_id DESC LIMIT 1").fetchone()
        with conn:
            cur = conn.execute(
                "INSERT INTO ARTICLE (reference, designation, type, poids_unitaire_g, seuil_bas)"
                " VALUES (?, ?, 'OUTIL', NULL, NULL)",
                (str(cmd["reference"]).strip(), str(cmd["designation"]).strip()),
            )
            conn.execute(
                "INSERT INTO OUTIL (article_id, tag_uid, emplacement_id, etat) VALUES (?, ?, ?, ?)",
                (cur.lastrowid, uid, loc["emplacement_id"] if loc else None, TOOL_STATUS_IN),
            )
        return "Outil enregistré : %s" % cmd["designation"]

    if action == "set_tool_state":
        _require(cmd, "outil_id", "etat")
        etat = cmd["etat"]
        if etat not in (TOOL_STATUS_IN, TOOL_STATUS_ARCHIVED):
            raise ValueError("état autorisé : au_coffre ou archivé")
        row = conn.execute("SELECT etat FROM OUTIL WHERE outil_id = ?",
                           (int(cmd["outil_id"]),)).fetchone()
        if row is None:
            raise ValueError("outil introuvable")
        if row["etat"] == TOOL_STATUS_OUT:
            # Forcing a borrowed tool back would break the checkout/return history.
            raise ValueError("outil sorti : il doit d'abord être rendu (scan)")
        with conn:
            conn.execute("UPDATE OUTIL SET etat = ? WHERE outil_id = ?", (etat, int(cmd["outil_id"])))
        return "Outil %s" % ("hors service" if etat == TOOL_STATUS_ARCHIVED else "remis en service")

    if action == "reset_demo":
        if not ALLOW_DEMO_RESET:
            raise PermissionError("demo reset is disabled")
        import reset_demo
        mv, ev, tools, total = reset_demo.reset(DB_PATH)
        return "Démo réinitialisée : %d événements supprimés, %d/%d outils au coffre" % (ev, tools, total)

    raise ValueError("action inconnue : %r" % action)


def handle_admin(client, msg):
    cmd_id = ""
    try:
        cmd = json.loads(msg.payload.decode("utf-8", errors="replace"))
        if not isinstance(cmd, dict):
            raise ValueError("payload is not a JSON object")
        cmd_id = str(cmd.get("id", ""))
        if not ADMIN_TOKEN or cmd.get("token") != ADMIN_TOKEN:
            raise PermissionError("jeton admin invalide")
        log.info("ADMIN %s %s", cmd.get("action"),
                 {k: v for k, v in cmd.items() if k not in ("token", "uid")})
        bump("admin_commands")
        with closing(db_connect()) as conn:
            message = run_admin_command(conn, cmd)
        ack = {"id": cmd_id, "ok": True, "message": message}
    except sqlite3.IntegrityError as exc:
        ack = {"id": cmd_id, "ok": False, "message": "refusé par la base : %s" % exc}
    except (ValueError, PermissionError, TypeError) as exc:
        ack = {"id": cmd_id, "ok": False, "message": str(exc)}
    except Exception as exc:
        log.exception("Admin command failed")
        ack = {"id": cmd_id, "ok": False, "message": "erreur interne : %s" % exc}
    if not ack["ok"]:
        log.warning("ADMIN refused: %s", ack["message"])
    client.publish(ADMIN_ACK_TOPIC, json.dumps(ack, ensure_ascii=False), qos=1)


def write_status():
    with STATUS_WRITE_LOCK:
        with STATS_LOCK:
            data = dict(STATS)
        with DEVICE_STATUS_LOCK:
            data["devices"] = {
                device: dict(status) for device, status in DEVICE_STATUS.items()
            }
        data["heartbeat"] = utc_now()
        data["pid"] = os.getpid()
        data["broker"] = "%s:%s" % (MQTT_HOST, MQTT_PORT)
        tmp = STATUS_FILE.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, STATUS_FILE)
        except OSError as exc:
            log.warning("Cannot write %s: %s", STATUS_FILE, exc)


# --------------------------------------------------------------------------- mqtt

def on_connect(client, userdata, flags, reason_code, properties=None):
    rc = getattr(reason_code, "value", reason_code)
    if rc == 0:
        log.info("Connected to MQTT broker %s:%s", MQTT_HOST, MQTT_PORT)
        with STATS_LOCK:
            STATS["mqtt_connected"] = True
        client.publish(STATUS_TOPIC, "online", qos=1, retain=True)
        client.subscribe(ADMIN_TOPIC, qos=1)
        sub_rc, _mid = client.subscribe(MQTT_TOPIC, qos=1)
        if sub_rc == mqtt.MQTT_ERR_SUCCESS:
            log.info("Subscribed to %s", MQTT_TOPIC)
        else:
            log.error("MQTT subscribe failed: %s", sub_rc)
        status_rc, _status_mid = client.subscribe(DEVICE_STATUS_TOPIC, qos=1)
        if status_rc == mqtt.MQTT_ERR_SUCCESS:
            log.info("Subscribed to %s", DEVICE_STATUS_TOPIC)
        else:
            log.error("Device status subscribe failed: %s", status_rc)
    else:
        log.error("MQTT connection refused: %s", reason_code)


def on_connect_fail(client, userdata):
    log.warning("MQTT connection to %s:%s failed; retrying...", MQTT_HOST, MQTT_PORT)


def on_disconnect(client, userdata, *args):
    reason = args[1] if len(args) >= 2 else (args[0] if args else "?")
    rc = getattr(reason, "value", reason)
    with STATS_LOCK:
        STATS["mqtt_connected"] = False
    if rc == 0:
        log.info("MQTT disconnected")
    else:
        log.warning("MQTT disconnected (%s); reconnecting...", reason)


def on_message(client, userdata, msg):
    with STATS_LOCK:
        STATS["messages"] += 1
        STATS["last_message"] = utc_now()
    if msg.topic == ADMIN_TOPIC:
        handle_admin(client, msg)
    elif msg.topic == STATUS_TOPIC:
        return
    elif device_from_status_topic(msg.topic) is not None:
        handle_device_status(msg)
    else:
        handle_message(client, msg)


def make_client():
    client_id = "atelier-bridge-%s" % os.getpid()
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    else:
        client = mqtt.Client(client_id=client_id)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    return client


def main():
    if not MQTT_USERNAME or len(MQTT_PASSWORD) < 16:
        log.error("Set BRIDGE_MQTT_USERNAME and a 16+ character BRIDGE_MQTT_PASSWORD")
        return 1
    if len(ADMIN_TOKEN) < 32:
        log.error("Set ATELIER_ADMIN_TOKEN to a random value of at least 32 characters")
        return 1
    if not 1 <= MQTT_PORT <= 65535:
        log.error("MQTT_PORT must be between 1 and 65535")
        return 1
    if not check_database():
        return 1

    client = make_client()
    client.on_connect = on_connect
    client.on_connect_fail = on_connect_fail
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.will_set(STATUS_TOPIC, "offline", qos=1, retain=True)
    with STATS_LOCK:
        STATS["started"] = utc_now()

    log.info(
        "Bridge starting: broker=%s:%s topic=%s db=%s",
        MQTT_HOST,
        MQTT_PORT,
        MQTT_TOPIC,
        DB_PATH,
    )
    try:
        client.connect_async(MQTT_HOST, MQTT_PORT, MQTT_KEEPALIVE)
        client.loop_start()
        while True:  # heartbeat for the dashboard's "bridge" light
            write_status()
            time.sleep(HEARTBEAT_SECONDS)
    except KeyboardInterrupt:
        log.info("Stopping bridge")
        client.publish(STATUS_TOPIC, "offline", qos=1, retain=True)
        client.disconnect()
        client.loop_stop()
        with STATS_LOCK:
            STATS["mqtt_connected"] = False
        write_status()
    except Exception:
        log.exception("Fatal MQTT error")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
