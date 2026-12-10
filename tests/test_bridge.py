import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bridge
import dash_data


class FakeCursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class EventConnection:
    def __init__(self, tool=None, recent=None, badge_user=None, existing_event=None):
        self.inserted_event = None
        self.tool = tool
        self.recent = recent
        self.badge_user = badge_user
        self.existing_event = existing_event
        self.movements = []
        self.updated_tool_state = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        if "SELECT code_erreur FROM EVENEMENT" in query:
            return FakeCursor(self.existing_event)
        if "FROM UTILISATEUR u LEFT JOIN ROLE" in query:
            return FakeCursor(self.badge_user)
        if "FROM EVENEMENT e" in query and "JOIN UTILISATEUR u" in query:
            return FakeCursor(self.recent)
        if "FROM OUTIL o JOIN ARTICLE" in query:
            return FakeCursor(self.tool)
        if "INSERT INTO EVENEMENT" in query:
            self.inserted_event = params
            return None
        if "INSERT INTO MOUVEMENT" in query:
            self.movements.append(params)
            return None
        if "UPDATE OUTIL SET etat" in query:
            self.updated_tool_state = params[0]
            return None
        raise AssertionError("Unexpected SQL: %s" % query)


class DeviceAgeTests(unittest.TestCase):
    def test_accepts_zero_and_seven_day_age(self):
        self.assertEqual(bridge.parse_age_s(0), 0)
        self.assertEqual(
            bridge.parse_age_s(bridge.MAX_DEVICE_AGE_SECONDS),
            bridge.MAX_DEVICE_AGE_SECONDS,
        )

    def test_ignores_negative_over_limit_and_non_numeric_age(self):
        invalid_values = (
            -1,
            bridge.MAX_DEVICE_AGE_SECONDS + 1,
            "30",
            True,
            float("inf"),
        )
        for value in invalid_values:
            with self.subTest(value=value), patch.object(bridge.log, "warning"):
                self.assertIsNone(bridge.parse_age_s(value))

    def test_valid_age_s_uses_server_receive_time_instead_of_device_ts(self):
        conn = EventConnection()
        with patch.object(bridge, "utc_now", return_value="2026-12-09T08:00:00Z"):
            result = bridge.process_event(
                conn,
                "L01",
                "age-1",
                "04A1B2C3",
                "scan",
                acquired="2026-12-09T07:00:00Z",
                age_s=30,
            )

        self.assertEqual(result[0], "unknown_tag")
        self.assertEqual(conn.inserted_event[3], "2026-12-09T07:59:30Z")
        self.assertEqual(conn.inserted_event[4], "local")

    def test_missing_age_s_keeps_existing_device_timestamp(self):
        conn = EventConnection()
        acquired = "2026-12-09T07:59:00Z"
        with patch.object(bridge, "utc_now", return_value="2026-12-09T08:00:00Z"):
            bridge.process_event(
                conn, "L01", "age-2", "04A1B2C3", "scan", acquired=acquired
            )

        self.assertEqual(conn.inserted_event[3], acquired)
        self.assertEqual(conn.inserted_event[4], "NTP")


class EventIdempotencyTests(unittest.TestCase):
    def test_unknown_tag_is_recorded_and_acknowledged_as_unknown(self):
        conn = EventConnection()
        with patch.object(bridge, "utc_now", return_value="2026-12-09T08:00:00Z"):
            result = bridge.process_event(
                conn, "L01", "unknown-1", "NO-SUCH-TAG", "scan"
            )

        self.assertEqual(result, ("unknown_tag", "", False))
        self.assertEqual(conn.inserted_event[0], "SCAN|L01|unknown-1")
        self.assertEqual(conn.inserted_event[6], "unknown_tag")
        self.assertEqual(conn.movements, [])

    def test_duplicate_event_id_is_acked_without_inserting_or_moving_twice(self):
        conn = EventConnection(existing_event={"code_erreur": None})
        with patch.object(bridge, "lookup_name", return_value="Alice"):
            result = bridge.process_event(conn, "L01", "same-id", "USER01", "scan")

        self.assertEqual(result, ("ok", "Alice", True))
        self.assertIsNone(conn.inserted_event)
        self.assertEqual(conn.movements, [])
        self.assertIsNone(conn.updated_tool_state)


class RolePermissionTests(unittest.TestCase):
    def setUp(self):
        self.tool = {
            "outil_id": 1,
            "article_id": 2,
            "tag_uid": "TOOL01",
            "emplacement_id": 3,
            "etat": bridge.TOOL_STATUS_IN,
            "designation": "Test tool",
            "reference": "TEST-TOOL",
        }

    def process_tool_scan(self, permissions, tool_state=None):
        tool = dict(self.tool)
        if tool_state is not None:
            tool["etat"] = tool_state
        conn = EventConnection(
            tool=tool,
            recent={"user_id": 7, "nom": "Alice", "permissions": permissions},
        )
        with patch.object(bridge, "utc_now", return_value="2026-12-09T08:00:00Z"):
            result = bridge.process_event(
                conn, "L01", "role-test", "TOOL01", "scan"
            )
        return conn, result

    def test_role_with_sortie_can_check_out_tool(self):
        conn, result = self.process_tool_scan("SORTIE,RETOUR")
        self.assertEqual(result[0], "ok")
        self.assertEqual(len(conn.movements), 1)
        self.assertEqual(conn.updated_tool_state, bridge.TOOL_STATUS_OUT)

    def test_role_without_sortie_is_refused_without_movement(self):
        conn, result = self.process_tool_scan("RETOUR")
        self.assertEqual(result[0], "error")
        self.assertEqual(conn.inserted_event[6], "permission_refusee")
        self.assertEqual(conn.movements, [])
        self.assertIsNone(conn.updated_tool_state)
        self.assertEqual(bridge.status_from_code("permission_refusee"), "error")

    def test_unknown_role_permissions_are_denied_by_default(self):
        conn, result = self.process_tool_scan(None)
        self.assertEqual(result[0], "error")
        self.assertEqual(conn.inserted_event[6], "permission_refusee")
        self.assertEqual(conn.movements, [])

    def test_role_with_retour_can_return_tool(self):
        conn, result = self.process_tool_scan(
            "RETOUR", tool_state=bridge.TOOL_STATUS_OUT
        )
        self.assertEqual(result[0], "ok")
        self.assertEqual(conn.updated_tool_state, bridge.TOOL_STATUS_IN)

    def test_deactivated_badge_keeps_revoked_behavior(self):
        conn = EventConnection(
            badge_user={
                "user_id": 9,
                "nom": "Revoked",
                "actif": 0,
                "permissions": "SORTIE,RETOUR",
            }
        )
        result = bridge.process_event(conn, "L01", "revoked", "USER09", "scan")
        self.assertEqual(result[0], "error")
        self.assertEqual(conn.inserted_event[6], "badge_revoked")

    def test_dashboard_labels_permission_refusal(self):
        self.assertEqual(dash_data.result_label("permission_refusee"),
                         "permission refusée")


class DeviceHealthTests(unittest.TestCase):
    def test_device_status_is_kept_in_memory_and_bridge_status_file(self):
        message = SimpleNamespace(
            topic="atelier/L01/status",
            payload=json.dumps(
                {"uptime_s": 120, "rssi": -48, "queue": 2, "fw": "1.1"}
            ).encode(),
        )
        with tempfile.TemporaryDirectory() as directory:
            status_path = Path(directory) / "bridge_status.json"
            with (
                patch.object(bridge, "STATUS_FILE", status_path),
                patch.object(bridge, "utc_now", return_value="2026-12-09T08:00:00Z"),
                patch.dict(bridge.DEVICE_STATUS, {}, clear=True),
            ):
                bridge.handle_device_status(message)
                self.assertEqual(bridge.DEVICE_STATUS["L01"]["rssi"], -48)
                saved = json.loads(status_path.read_text(encoding="utf-8"))

        self.assertTrue(saved["devices"]["L01"]["online"])
        self.assertEqual(saved["devices"]["L01"]["queue"], 2)

    def test_last_will_marks_device_offline_and_preserves_last_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            status_path = Path(directory) / "bridge_status.json"
            with (
                patch.object(bridge, "STATUS_FILE", status_path),
                patch.object(bridge, "utc_now", return_value="2026-12-09T08:01:00Z"),
                patch.dict(
                    bridge.DEVICE_STATUS,
                    {"L01": {"rssi": -48, "queue": 2, "online": True}},
                    clear=True,
                ),
            ):
                bridge.handle_device_status(
                    SimpleNamespace(topic="atelier/L01/status", payload=b"offline")
                )
                saved = json.loads(status_path.read_text(encoding="utf-8"))

        self.assertFalse(saved["devices"]["L01"]["online"])
        self.assertEqual(saved["devices"]["L01"]["rssi"], -48)

    def test_dashboard_marks_status_silent_for_over_sixty_seconds_offline(self):
        now = datetime(2026, 12, 9, 8, 1, 1, tzinfo=timezone.utc)
        health = dash_data.device_status_table(
            {
                "devices": {
                    "L01": {
                        "online": True,
                        "last_seen": "2026-12-09T08:00:00Z",
                        "rssi": -45,
                        "queue": 3,
                    }
                }
            },
            now=now,
        )
        self.assertEqual(health.iloc[0]["État"], "Hors ligne")
        self.assertEqual(health.iloc[0]["RSSI (dBm)"], -45)
        self.assertEqual(health.iloc[0]["File"], 3)

    def test_dashboard_lists_known_device_without_status_as_offline(self):
        health = dash_data.device_status_table({}, known_devices=["L01"])
        self.assertEqual(health.iloc[0]["État"], "Hors ligne")
        self.assertEqual(health.iloc[0]["Dernière vue UTC"], "—")


if __name__ == "__main__":
    unittest.main()
