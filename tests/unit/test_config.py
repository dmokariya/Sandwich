"""Configuration: fixed port, loopback host, path resolution."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from app.config import REQUIRED_PORT, ConfigError, load_settings


class PortTests(unittest.TestCase):
    def test_default_port_is_6262(self) -> None:
        settings = load_settings(environ={})
        self.assertEqual(settings.port, 6262)
        self.assertEqual(REQUIRED_PORT, 6262)

    def test_any_other_port_is_refused(self) -> None:
        for value in ("6263", "80", "0", "65535", "not-a-port"):
            with self.subTest(value=value):
                with self.assertRaises(ConfigError):
                    load_settings(environ={"APP_PORT": value})

    def test_env_file_port_is_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            env = pathlib.Path(raw) / ".env"
            env.write_text("APP_PORT=6263\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(env_path=env, environ={})

    def test_env_file_6262_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            env = pathlib.Path(raw) / ".env"
            env.write_text("APP_PORT=6262\n", encoding="utf-8")
            self.assertEqual(load_settings(env_path=env, environ={}).port, 6262)

    def test_non_loopback_host_is_refused(self) -> None:
        with self.assertRaises(ConfigError):
            load_settings(environ={"APP_PORT": "6262", "APP_HOST": "0.0.0.0"})

    def test_backup_destination_defaults_outside_repo(self) -> None:
        settings = load_settings(environ={})
        self.assertIn("TradingBackups", str(settings.backup_dir))
        self.assertTrue(str(settings.backup_dir).endswith("Sandwich"))


if __name__ == "__main__":
    unittest.main()
