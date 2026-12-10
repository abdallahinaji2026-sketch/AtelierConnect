import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

import notifier


class FakeCursor:
    def __init__(self, rows=(), value=None):
        self.rows = rows
        self.value = value

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return (self.value,)


class FakeConnection:
    def __init__(self, tools_in=1):
        self.closed = False
        self.queries = []
        self.tools_in = tools_in

    def execute(self, query):
        if self.closed:
            raise AssertionError("query attempted after the connection was closed")
        self.queries.append(query)
        if "SELECT event_id" in query:
            return FakeCursor([{"event_id": "event-1", "source_id": "L01"}])
        if "SELECT COUNT(*)" in query:
            return FakeCursor(value=self.tools_in)
        raise AssertionError("unexpected query: %s" % query)

    def close(self):
        self.closed = True


class FakeResponse:
    def __init__(self, body=b'{"ok":true}'):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class NotifierTests(unittest.TestCase):
    def test_missing_credentials_exits_without_starting_poll_loop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_path = Path(temp_dir) / "firebase.json"
            output = io.StringIO()
            with (
                patch.object(notifier, "CRED_PATH", str(missing_path)),
                patch.object(notifier, "TELEGRAM_BOT_TOKEN", ""),
                patch.object(notifier, "TELEGRAM_CHAT_ID", ""),
                patch.object(notifier, "load_state") as load_state,
                contextlib.redirect_stdout(output),
            ):
                result = notifier.main([])

        self.assertEqual(result, 1)
        self.assertEqual(
            output.getvalue(),
            "Firebase credentials not found at %s; notifier not started.\n"
            % missing_path,
        )
        load_state.assert_not_called()

    def test_invalid_state_exits_clearly_instead_of_silently_resetting(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "notifier_state.json"
            state_path.write_text("{", encoding="utf-8")
            output = io.StringIO()
            with (
                patch.object(notifier, "STATE_FILE", state_path),
                patch.object(notifier, "init_notifications", return_value="telegram"),
                patch.object(notifier, "connect_ro") as connect_ro,
                contextlib.redirect_stdout(output),
            ):
                result = notifier.main([])

        self.assertEqual(result, 1)
        self.assertIn("Notifier state error:", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())
        connect_ro.assert_not_called()

    def test_alert_queries_share_connection_and_record_only_successful_sends(self):
        for send_succeeded in (False, True):
            with self.subTest(send_succeeded=send_succeeded):
                conn = FakeConnection()
                saved_states = []
                send_calls = []
                with (
                    patch.object(notifier, "init_notifications", return_value="firebase"),
                    patch.object(notifier, "load_state", return_value=set()),
                    patch.object(notifier, "connect_ro", return_value=conn),
                    patch.object(
                        notifier,
                        "send_notification",
                        side_effect=lambda *args: (
                            send_calls.append(args) or send_succeeded
                        ),
                    ),
                    patch.object(
                        notifier,
                        "save_state",
                        side_effect=lambda state: saved_states.append(set(state)),
                    ),
                    patch.object(notifier.time, "sleep", side_effect=KeyboardInterrupt),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    notifier.main([])

                self.assertTrue(conn.closed)
                self.assertEqual(len(conn.queries), 2)
                self.assertEqual(len(send_calls), 2)
                self.assertEqual(
                    {"event-1", "tools_in_1"} & saved_states[0],
                    {"event-1", "tools_in_1"} if send_succeeded else set(),
                )

    def test_send_notification_reports_delivery_success(self):
        messaging = SimpleNamespace(
            Message=lambda **kwargs: kwargs,
            Notification=lambda **kwargs: kwargs,
            send=lambda message: "message-id",
        )
        with (
            patch.object(
                notifier, "firebase_admin", SimpleNamespace(_apps=[object()])
            ),
            patch.object(notifier, "messaging", messaging),
        ):
            self.assertTrue(notifier.send_notification("title", "body"))

        def fail_send(message):
            raise RuntimeError("offline")

        messaging.send = fail_send
        with (
            patch.object(
                notifier, "firebase_admin", SimpleNamespace(_apps=[object()])
            ),
            patch.object(notifier, "messaging", messaging),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertFalse(notifier.send_notification("title", "body"))

    def test_telegram_send_uses_environment_credentials_without_logging_token(self):
        token = "test-token-not-for-production"
        with (
            patch.object(notifier, "TELEGRAM_BOT_TOKEN", token),
            patch.object(notifier, "TELEGRAM_CHAT_ID", "chat-123"),
            patch.object(notifier, "urlopen", return_value=FakeResponse()) as urlopen,
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = notifier.send_telegram_notification("Title", "Body")

        request = urlopen.call_args.args[0]
        fields = parse_qs(request.data.decode("utf-8"))
        self.assertTrue(result)
        self.assertEqual(fields, {"chat_id": ["chat-123"], "text": ["Title\nBody"]})
        self.assertNotIn(token, output.getvalue())

    def test_test_command_sends_one_telegram_message_without_polling(self):
        token = "test-token-not-for-production"
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_path = Path(temp_dir) / "firebase.json"
            output = io.StringIO()
            with (
                patch.object(notifier, "CRED_PATH", str(missing_path)),
                patch.object(notifier, "TELEGRAM_BOT_TOKEN", token),
                patch.object(notifier, "TELEGRAM_CHAT_ID", "chat-123"),
                patch.object(notifier, "urlopen", return_value=FakeResponse()),
                patch.object(notifier, "connect_ro") as connect_ro,
                contextlib.redirect_stdout(output),
            ):
                result = notifier.main(["--test"])

        self.assertEqual(result, 0)
        self.assertNotIn(token, output.getvalue())
        connect_ro.assert_not_called()

    def test_telegram_failure_is_reported_as_delivery_failure(self):
        with (
            patch.object(notifier, "TELEGRAM_BOT_TOKEN", "test-token"),
            patch.object(notifier, "TELEGRAM_CHAT_ID", "chat-123"),
            patch.object(
                notifier, "urlopen", return_value=FakeResponse(b'{"ok":false}')
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertFalse(notifier.send_telegram_notification("Title", "Body"))


if __name__ == "__main__":
    unittest.main()
