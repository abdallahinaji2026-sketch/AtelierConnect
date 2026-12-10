#!/usr/bin/env python3
"""Start the AtelierConnect dashboard and MQTT bridge from local secrets."""
import argparse
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SECRETS_PATH = ROOT / ".streamlit" / "secrets.toml"
procs = []


def load_environment(local_test_mode=False):
    if not SECRETS_PATH.is_file():
        raise FileNotFoundError(
            "Create .streamlit/secrets.toml from .streamlit/secrets.toml.example"
        )

    with SECRETS_PATH.open("rb") as secrets_file:
        config = tomllib.load(secrets_file)

    mqtt = config.get("mqtt", {})
    if not local_test_mode:
        auth = config.get("auth", {})
        access = config.get("access", {})
        required_auth = ("redirect_uri", "cookie_secret", "client_id",
                         "client_secret", "server_metadata_url")
        if any(not str(auth.get(key, "")).strip() or
               str(auth.get(key, "")).startswith("REPLACE_")
               for key in required_auth):
            raise ValueError("Complete the OIDC [auth] settings in secrets.toml")
        if len(str(auth["cookie_secret"])) < 32:
            raise ValueError("OIDC cookie_secret must contain at least 32 characters")

        allowed_values = access.get("allowed_emails", [])
        admin_values = access.get("admin_emails", [])
        if not isinstance(allowed_values, list) or not isinstance(admin_values, list):
            raise ValueError("allowed_emails and admin_emails must be TOML lists")
        allowed = {str(value).strip().casefold()
                   for value in allowed_values if str(value).strip()}
        admins = {str(value).strip().casefold()
                  for value in admin_values if str(value).strip()}
        if (not allowed or not admins or not admins.issubset(allowed) or
                any(email.endswith("@example.com") for email in allowed)):
            raise ValueError("Configure allowed_emails and admin_emails; admins must be allowed")

    mqtt_required = (
        "host", "port", "bridge_username", "bridge_password",
        "dashboard_username", "dashboard_password", "device_username",
        "device_password", "admin_token",
    )
    if any(not str(mqtt.get(key, "")).strip() for key in mqtt_required):
        raise ValueError("Complete all required MQTT values in the [mqtt] section")
    if len(str(mqtt["admin_token"])) < 32:
        raise ValueError("MQTT admin_token must contain at least 32 characters")
    for key in ("bridge_password", "dashboard_password", "device_password"):
        if len(str(mqtt[key])) < 16 or str(mqtt[key]).startswith("REPLACE_"):
            raise ValueError("Replace MQTT password placeholders with 16+ character secrets")
    if any(str(mqtt[key]).startswith("REPLACE_")
           for key in ("host", "admin_token", "bridge_username",
                       "dashboard_username", "device_username")):
        raise ValueError("Replace MQTT host and admin_token placeholders")
    try:
        port = int(mqtt["port"])
    except (TypeError, ValueError) as exc:
        raise ValueError("MQTT port must be an integer between 1 and 65535") from exc
    if not 1 <= port <= 65535:
        raise ValueError("MQTT port must be between 1 and 65535")
    for key in ("allow_demo_reset", "enable_simulator"):
        if key in mqtt and not isinstance(mqtt[key], bool):
            raise ValueError("%s must be a TOML boolean" % key)

    env = os.environ.copy()
    env.update({
        "MQTT_HOST": str(mqtt["host"]),
        "MQTT_PORT": str(port),
        "BRIDGE_MQTT_USERNAME": str(mqtt["bridge_username"]),
        "BRIDGE_MQTT_PASSWORD": str(mqtt["bridge_password"]),
        "DEVICE_MQTT_USERNAME": str(mqtt["device_username"]),
        "DEVICE_MQTT_PASSWORD": str(mqtt["device_password"]),
        "ATELIER_ADMIN_TOKEN": str(mqtt["admin_token"]),
        "ALLOW_DEMO_RESET": str(mqtt.get("allow_demo_reset", False)).lower(),
        "ENABLE_SIMULATOR": str(mqtt.get("enable_simulator", False)).lower(),
        "ATELIER_LOCAL_TEST_MODE": str(local_test_mode).lower(),
    })
    if local_test_mode:
        env["STREAMLIT_SERVER_ADDRESS"] = "127.0.0.1"
    return env


def start(command, env):
    process = subprocess.Popen(command, cwd=ROOT, env=env)
    procs.append(process)
    return process


def stop_all():
    for process in procs:
        try:
            process.terminate()
        except OSError:
            pass
    for process in procs:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def main():
    parser = argparse.ArgumentParser(description="Run the local AtelierConnect dashboard and bridge")
    parser.add_argument(
        "--local-test",
        action="store_true",
        help="skip OIDC for localhost hardware testing; never expose this mode",
    )
    args = parser.parse_args()

    try:
        env = load_environment(local_test_mode=args.local_test)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print("Configuration error: %s" % exc, file=sys.stderr)
        return 1

    if args.local_test:
        print("Starting local-test mode (OIDC disabled; localhost only)...")
    else:
        print("Starting authenticated bridge...")
    start([sys.executable, "bridge.py"], env)
    time.sleep(2)
    print("Starting dashboard on http://localhost:8501 ...")
    start([sys.executable, "-m", "streamlit", "run", "app.py"], env)
    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping...")
        stop_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
