import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_demo


VALID_CONFIG = """\
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "cookie-secret-value-with-more-than-32-characters"
client_id = "test-client"
client_secret = "test-client-secret"
server_metadata_url = "https://issuer.test/.well-known/openid-configuration"

[access]
allowed_emails = ["operator@test.invalid", "admin@test.invalid"]
admin_emails = ["admin@test.invalid"]

[mqtt]
host = "localhost"
port = 1883
bridge_username = "atelier_bridge"
bridge_password = "bridge-password-value"
dashboard_username = "atelier_dashboard"
dashboard_password = "dashboard-password-value"
device_username = "atelier_l01"
device_password = "device-password-value"
admin_token = "admin-token-value-with-more-than-32-characters"
allow_demo_reset = false
enable_simulator = false
"""


class RunDemoConfigTests(unittest.TestCase):
    def load_config(self, content):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        secrets_path = Path(temporary_directory.name) / "secrets.toml"
        secrets_path.write_text(content, encoding="utf-8")
        return patch.object(run_demo, "SECRETS_PATH", secrets_path)

    def test_valid_config_exports_role_credentials_and_safe_flags(self):
        with self.load_config(VALID_CONFIG), patch.dict("os.environ", {}, clear=True):
            env = run_demo.load_environment()

        self.assertEqual(env["BRIDGE_MQTT_USERNAME"], "atelier_bridge")
        self.assertEqual(env["DEVICE_MQTT_USERNAME"], "atelier_l01")
        self.assertEqual(env["ALLOW_DEMO_RESET"], "false")
        self.assertEqual(env["ENABLE_SIMULATOR"], "false")

    def test_rejects_placeholder_oidc_credentials(self):
        config = VALID_CONFIG.replace('client_id = "test-client"',
                                      'client_id = "REPLACE_WITH_CLIENT_ID"')
        with self.load_config(config):
            with self.assertRaisesRegex(ValueError, "OIDC"):
                run_demo.load_environment()

    def test_local_test_mode_skips_oidc_but_keeps_mqtt_credentials(self):
        config = VALID_CONFIG.replace('client_id = "test-client"',
                                      'client_id = "REPLACE_WITH_CLIENT_ID"')
        with self.load_config(config):
            env = run_demo.load_environment(local_test_mode=True)

        self.assertEqual(env["ATELIER_LOCAL_TEST_MODE"], "true")
        self.assertEqual(env["STREAMLIT_SERVER_ADDRESS"], "127.0.0.1")
        self.assertEqual(env["BRIDGE_MQTT_USERNAME"], "atelier_bridge")

    def test_local_test_mode_still_rejects_weak_mqtt_password(self):
        config = VALID_CONFIG.replace('device_password = "device-password-value"',
                                      'device_password = "short"')
        with self.load_config(config):
            with self.assertRaisesRegex(ValueError, "16\\+ character"):
                run_demo.load_environment(local_test_mode=True)

    def test_rejects_admin_not_in_allowlist(self):
        config = VALID_CONFIG.replace('admin_emails = ["admin@test.invalid"]',
                                      'admin_emails = ["outsider@test.invalid"]')
        with self.load_config(config):
            with self.assertRaisesRegex(ValueError, "admins must be allowed"):
                run_demo.load_environment()

    def test_rejects_weak_mqtt_password(self):
        config = VALID_CONFIG.replace('device_password = "device-password-value"',
                                      'device_password = "short"')
        with self.load_config(config):
            with self.assertRaisesRegex(ValueError, "16\\+ character"):
                run_demo.load_environment()

    def test_rejects_string_instead_of_boolean_feature_flag(self):
        config = VALID_CONFIG.replace("allow_demo_reset = false",
                                      'allow_demo_reset = "false"')
        with self.load_config(config):
            with self.assertRaisesRegex(ValueError, "TOML boolean"):
                run_demo.load_environment()


if __name__ == "__main__":
    unittest.main()
