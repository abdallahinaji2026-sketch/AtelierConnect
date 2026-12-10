import unittest
from types import MappingProxyType

from mqtt_config import copy_mqtt_settings


class MqttConfigTests(unittest.TestCase):
    def test_copies_immutable_secrets_before_port_normalization(self):
        secrets_section = MappingProxyType({"host": "localhost", "port": "1883"})

        config = copy_mqtt_settings(secrets_section)
        config["port"] = int(config["port"])

        self.assertEqual(config["port"], 1883)
        self.assertEqual(secrets_section["port"], "1883")
        self.assertIsNot(config, secrets_section)


if __name__ == "__main__":
    unittest.main()
