#!/usr/bin/env python3
"""Firebase (FCM) notifier for AtelierConnect. Runs alongside bridge.py."""
import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("ATELIER_DB", ROOT / "db" / "atelier.db"))
CRED_PATH = os.environ.get("FIREBASE_CREDENTIALS", str(ROOT / "secrets" / "firebase.json"))
FCM_TOPIC = os.environ.get("FCM_TOPIC", "atelier_alerts")
POLL_SECONDS = int(os.environ.get("NOTIFIER_POLL", "5"))
STATE_FILE = ROOT / "notifier_state.json"
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
firebase_admin = None
credentials = None
messaging = None


def load_state():
    try:
        stored = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            "Could not read notifier state %s: %s" % (STATE_FILE, exc)
        ) from exc
    if not isinstance(stored, list) or any(
        not isinstance(item, str) for item in stored
    ):
        raise RuntimeError("Invalid notifier state format in %s" % STATE_FILE)
    return set(stored)


def save_state(state):
    STATE_FILE.write_text(json.dumps(sorted(state)), encoding="utf-8")


def connect_ro():
    uri = "file:%s?mode=ro" % DB_PATH.as_posix()
    conn = sqlite3.connect(uri, uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def init_firebase():
    global firebase_admin, credentials, messaging
    if not Path(CRED_PATH).is_file():
        print("Firebase credentials not found at %s; notifier not started." % CRED_PATH)
        return False
    try:
        import firebase_admin as firebase_admin_module
        from firebase_admin import credentials as credentials_module
        from firebase_admin import messaging as messaging_module
    except ImportError:
        print("firebase-admin is required; notifier not started.")
        return False

    firebase_admin = firebase_admin_module
    credentials = credentials_module
    messaging = messaging_module
    try:
        cred = credentials.Certificate(CRED_PATH)
        firebase_admin.initialize_app(cred)
    except (OSError, RuntimeError, ValueError) as exc:
        print("Firebase initialization failed (%s)." % type(exc).__name__)
        return False
    print("Firebase initialized; topic=%s" % FCM_TOPIC)
    return True


def telegram_configured():
    return bool(TELEGRAM_BOT_TOKEN.strip() and TELEGRAM_CHAT_ID.strip())


def init_notifications():
    if Path(CRED_PATH).is_file():
        if init_firebase():
            return "firebase"
        if telegram_configured():
            print("Firebase unavailable; using Telegram notification fallback.")
            return "telegram"
        return None
    if telegram_configured():
        print(
            "Firebase credentials not found at %s; using Telegram notifications."
            % CRED_PATH
        )
        return "telegram"
    print("Firebase credentials not found at %s; notifier not started." % CRED_PATH)
    return None


def send_telegram_notification(title, body):
    if not telegram_configured():
        print("Telegram notification skipped; bot token or chat ID is not configured.")
        return False

    request = Request(
        "https://api.telegram.org/bot%s/sendMessage" % TELEGRAM_BOT_TOKEN,
        data=urlencode(
            {"chat_id": TELEGRAM_CHAT_ID, "text": "%s\n%s" % (title, body)}
        ).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
        if isinstance(result, dict) and result.get("ok") is True:
            print("Telegram notification delivered.")
            return True
        print("Telegram rejected the notification.")
        return False
    except HTTPError as exc:
        print("Telegram notification failed (HTTP %s)." % exc.code)
        return False
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        print("Telegram notification failed (%s)." % type(exc).__name__)
        return False


def send_notification(title, body):
    if firebase_admin is not None and firebase_admin._apps:
        try:
            msg = messaging.Message(
                notification=messaging.Notification(title=title, body=body),
                topic=FCM_TOPIC,
            )
            messaging.send(msg)
            print("FCM sent: %s | %s" % (title, body))
            return True
        except Exception as exc:
            print("FCM error (%s)." % type(exc).__name__)
            if not telegram_configured():
                return False
            print("Attempting Telegram fallback.")
    return send_telegram_notification(title, body)


def main(argv=None):
    parser = argparse.ArgumentParser(description="AtelierConnect notifications")
    parser.add_argument(
        "--test",
        action="store_true",
        help="send one test notification and exit",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    backend = init_notifications()
    if backend is None:
        return 1
    if args.test:
        return 0 if send_notification(
            "AtelierConnect test", "Test notification sent."
        ) else 1

    try:
        state = load_state()
    except RuntimeError as exc:
        print("Notifier state error: %s" % exc)
        return 1
    print(
        "Notifier running via %s; polling %s every %ds"
        % (backend, DB_PATH, POLL_SECONDS)
    )
    try:
        while True:
            try:
                conn = connect_ro()
                try:
                    rows = conn.execute(
                        "SELECT event_id, source_id, code_erreur FROM EVENEMENT "
                        "WHERE code_erreur = 'unknown_tag'"
                    ).fetchall()
                    try:
                        tools_in = conn.execute(
                            "SELECT COUNT(*) FROM OUTIL WHERE etat = 'au_coffre'"
                        ).fetchone()[0]
                    except sqlite3.Error:
                        tools_in = None
                finally:
                    conn.close()

                for r in rows:
                    eid = r["event_id"]
                    if eid in state:
                        continue
                    if send_notification(
                        "AtelierConnect",
                        "Unknown tag on %s" % (r["source_id"] or "device"),
                    ):
                        state.add(eid)

                # Alert when only one tool remains in the safe
                if tools_in == 1:
                    if "tools_in_1" not in state:
                        if send_notification(
                            "AtelierConnect",
                            "Il ne reste qu'un seul outil au coffre !",
                        ):
                            state.add("tools_in_1")
                elif tools_in is not None:
                    state.discard("tools_in_1")

                save_state(state)
            except sqlite3.Error as exc:
                print("DB error: %s" % exc)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print("Notifier stopped.")
        save_state(state)


if __name__ == "__main__":
    raise SystemExit(main())
