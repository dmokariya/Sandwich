"""Credential redaction: known values, bearer tokens, logging filter."""
from __future__ import annotations

import logging
import pathlib
import tempfile
import unittest

from app.redaction import MASK, RedactionFilter, Redactor, secret_values


class RedactorTests(unittest.TestCase):
    def test_known_environment_values_are_masked(self) -> None:
        redactor = Redactor.from_environment({
            "SANDWICH_API_TOKEN": "super-secret-token-value",
            "APP_PORT": "6262",
        })
        text = redactor.redact(
            "token=super-secret-token-value port=6262")
        self.assertNotIn("super-secret-token-value", text)
        self.assertIn(MASK, text)
        self.assertIn("6262", text)

    def test_short_placeholders_are_left_alone(self) -> None:
        self.assertEqual(secret_values({"API_TOKEN": "change_me"}), [])

    def test_bearer_header_is_masked(self) -> None:
        redactor = Redactor()
        text = redactor.redact(
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345")
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz012345", text)
        self.assertIn(MASK, text)

    def test_assignment_shape_is_masked(self) -> None:
        redactor = Redactor()
        text = redactor.redact("client_secret=abcd1234efgh5678")
        self.assertNotIn("abcd1234efgh5678", text)
        self.assertIn(MASK, text)

    def test_env_file_loader(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / ".env"
            path.write_text(
                "SANDWICH_API_TOKEN=0123456789abcdef\nNO_PROXY=localhost\n",
                encoding="utf-8")
            redactor = Redactor.from_env_file(path)
        self.assertNotIn("0123456789abcdef", redactor.redact(
            "value=0123456789abcdef"))

    def test_logging_filter_masks_arguments(self) -> None:
        record = logging.LogRecord(
            "sandwich", logging.INFO, __file__, 1,
            "contact %s", ("secret-value-123456",), None)
        RedactionFilter(
            Redactor(["secret-value-123456"])).filter(record)
        self.assertNotIn("secret-value-123456", record.getMessage())
        self.assertIn(MASK, record.getMessage())


if __name__ == "__main__":
    unittest.main()
