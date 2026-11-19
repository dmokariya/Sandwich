"""Credential and secret redaction.

Two layers protect secrets:

1. ``Redactor`` masks known values from the environment and common bearer/token
   shapes before text reaches a log, an exception message or an archive.
2. ``tools/ci/verify.py`` scans tracked files for live ``.env`` values and fails
   the build if one appears.

The redactor is deliberately conservative: over-redacting a log line is safe,
leaking one is not.
"""
from __future__ import annotations

import logging
import pathlib
import re
from typing import Dict, Iterable, List

MASK = "[REDACTED]"

_SECRET_KEY = re.compile(
    r"(?i)(secret|token|passw(?:or)?d|api[_-]?key|private[_-]?key|"
    r"access[_-]?key|auth|credential|proxy)")
_NOT_SECRET_KEY = re.compile(r"(?i)^(no_proxy|http_proxy_required)$")

_GENERIC_PATTERNS = (
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)\S+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)"
               r"[\"']?[^\s\"',}]{8,}"),
)


def _is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY.search(key)) and not bool(_NOT_SECRET_KEY.search(key))


def secret_values(environment: Dict[str, str]) -> List[str]:
    """Return environment values that must never be printed.

    Short values are ignored so placeholders such as ``change_me`` do not cause
    noisy false positives.
    """
    values: List[str] = []
    for key, value in environment.items():
        value = (value or "").strip()
        if len(value) >= 12 and _is_secret_key(key):
            values.append(value)
    return values


class Redactor:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = sorted(
            {s for s in secrets if len(s) >= 8}, key=len, reverse=True)

    @classmethod
    def from_environment(cls, environment: Dict[str, str]) -> "Redactor":
        return cls(secret_values(environment))

    @classmethod
    def from_env_file(cls, path: pathlib.Path) -> "Redactor":
        from app.config import read_env_file  # local import avoids a cycle
        return cls.from_environment(read_env_file(path))

    def redact(self, text: str) -> str:
        result = str(text)
        for value in self._secrets:
            result = result.replace(value, MASK)
        for pattern in _GENERIC_PATTERNS:
            result = pattern.sub(lambda m: m.group(1) + MASK, result)
        return result


class RedactionFilter(logging.Filter):
    """Logging filter that applies a ``Redactor`` to every record."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redactor.redact(str(record.msg))
        if record.args:
            try:
                rendered = record.getMessage()
            except Exception:  # pragma: no cover - malformed args only
                rendered = str(record.args)
            record.msg = self.redactor.redact(rendered)
            record.args = ()
        return True


def install_filter(logger: logging.Logger, redactor: Redactor) -> None:
    logger.addFilter(RedactionFilter(redactor))
