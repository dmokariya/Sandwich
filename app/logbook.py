"""Durable operational logging for Sandwich.

Every significant runtime event is written to two places:

1. ``system_logs`` in SQLite, carrying level, subsystem, message and a JSON
   metadata payload (exception type, message and a bounded traceback when one
   exists). This is the durable, queryable record.
2. ``logs/sandwich.log`` through ``RotatingFileHandler`` (5 MB, five files) so
   the record survives even when SQLite is unavailable or the row cannot be
   written.

The SQLite connection is shared by every worker, so ``LogBook`` accepts the
caller's lock and serialises its write through it. Logging must never raise
into a business path: every failure falls back to the file handler and is
otherwise ignored.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import pathlib
import sqlite3
import sys
import threading
import time
import traceback
from typing import Any, Dict, Mapping, Optional, Tuple

from app.redaction import Redactor

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LEVEL_NUMBER = {name: getattr(logging, name) for name in LEVELS}
_SEVERITY = {name: index for index, name in enumerate(LEVELS)}
_MAX_MESSAGE = 2_000
_MAX_TRACEBACK = 4_000
_LOGGER_NAME = "sandwich"
_root = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_LOG_PATH = _root / "logs" / "sandwich.log"

_logger = logging.getLogger(_LOGGER_NAME)
_logger.setLevel(logging.DEBUG)
_logger.propagate = False
if not _logger.handlers:
    # Until configure() runs (notably in tests), discard records instead of
    # letting logging's last-resort handler write them to stderr.
    _logger.addHandler(logging.NullHandler())
_configured_path: Optional[pathlib.Path] = None


def _utc_converter(*_args: object) -> time.struct_time:
    return time.gmtime()


def configure(path: Optional[Any] = None,
              redactor: Optional[Redactor] = None,
              force: bool = False,
              stream: bool = True) -> pathlib.Path:
    """Install the rotating file handler once and return the log path.

    ``path`` defaults to ``logs/sandwich.log`` under the repository root.
    ``force`` rebuilds the handlers, which tests use with a temporary path.
    """
    global _configured_path
    target = pathlib.Path(path).expanduser() if path else DEFAULT_LOG_PATH
    if not target.is_absolute():
        target = (_root / target).resolve()
    if _configured_path is not None and not force:
        return _configured_path

    for handler in list(_logger.handlers):
        _logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    target.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        str(target), maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    formatter = logging.Formatter(
        "%(asctime)sZ %(levelname)s [%(subsystem)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S")
    formatter.converter = _utc_converter
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)
    if redactor is not None:
        file_handler.addFilter(_RedactionFilter(redactor))
    _logger.addHandler(file_handler)

    # Errors stay visible on the console as well; routine rows do not.
    if stream:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.ERROR)
        stream_handler.setFormatter(formatter)
        if redactor is not None:
            stream_handler.addFilter(_RedactionFilter(redactor))
        _logger.addHandler(stream_handler)

    _configured_path = target
    return target


class _RedactionFilter(logging.Filter):
    """Apply the project redactor to a formatted record."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = self.redactor.redact(record.getMessage())
            record.args = ()
        except Exception:  # pragma: no cover - defensive only
            pass
        return True


def _normalise_level(level: object) -> str:
    text = str(level or "INFO").upper()
    return text if text in _LEVEL_NUMBER else "ERROR"


def _redact_text(redactor: Optional[Redactor], text: str) -> str:
    if redactor is None:
        return text
    try:
        return redactor.redact(text)
    except Exception:  # pragma: no cover - defensive only
        return text


def _exception_payload(exc: BaseException) -> Dict[str, str]:
    error_type = type(exc).__name__
    try:
        rendered = str(exc)
    except Exception:  # pragma: no cover - exotic __str__
        rendered = "<unprintable>"
    try:
        formatted = "".join(traceback.format_exception(
            type(exc), exc, exc.__traceback__))
    except Exception:  # pragma: no cover - defensive only
        formatted = ""
    return {
        "error_type": error_type,
        "error": rendered[:_MAX_MESSAGE],
        "traceback": formatted[-_MAX_TRACEBACK:],
    }


def _write_file(level: str, subsystem: str, message: str,
                payload: Mapping[str, Any]) -> None:
    detail = ""
    error_type = payload.get("error_type")
    if error_type:
        detail = " | {0}: {1}".format(error_type, payload.get("error", ""))
        formatted = payload.get("traceback")
        if formatted:
            detail += "\n" + str(formatted).rstrip()
    try:
        _logger.log(_LEVEL_NUMBER[level], "%s%s", message, detail,
                    extra={"subsystem": subsystem})
    except Exception:  # pragma: no cover - logging must never raise
        pass


def _insert_row(conn: sqlite3.Connection, lock: Any, level: str,
                subsystem: str, message: str, metadata_json: str) -> None:
    with lock:
        # isolation_level=None: the insert is atomic on its own. Never call
        # commit() here; a worker may be inside an explicit transaction.
        conn.execute(
            "INSERT INTO system_logs (level, subsystem, message, metadata_json)"
            " VALUES (?,?,?,?)",
            (level, subsystem[:_MAX_MESSAGE], message[:_MAX_MESSAGE],
             metadata_json))


class LogBook:
    """Write runtime events for one shared SQLite connection."""

    def __init__(self, conn: sqlite3.Connection, lock: Any = None,
                 redactor: Optional[Redactor] = None,
                 throttle_seconds: float = 0.0) -> None:
        self.conn = conn
        self.lock = lock if lock is not None else threading.RLock()
        self.redactor = redactor
        # Repeating identical background failures (the same symbol every
        # sweep) are collapsed into one row per window with a repeat count.
        # Foreground/request errors keep the default of zero: every one shows.
        try:
            self.throttle_seconds = max(0.0, float(throttle_seconds))
        except (TypeError, ValueError):
            self.throttle_seconds = 0.0
        self._recent: Dict[str, list] = {}
        self._throttle_lock = threading.Lock()

    def _admit(self, key: str) -> Tuple[bool, int]:
        if self.throttle_seconds <= 0:
            return True, 0
        moment = time.monotonic()
        with self._throttle_lock:
            if len(self._recent) > 1_024:
                self._recent.clear()
            entry = self._recent.get(key)
            if entry is None:
                self._recent[key] = [moment, 0]
                return True, 0
            if moment - entry[0] < self.throttle_seconds:
                entry[1] += 1
                return False, 0
            repeats = int(entry[1])
            entry[0] = moment
            entry[1] = 0
            return True, repeats

    def record(self, level: str, subsystem: str, message: str,
               metadata: Optional[Mapping[str, Any]] = None,
               exc: Optional[BaseException] = None) -> None:
        level = _normalise_level(level)
        subsystem = str(subsystem or "app")[:80]
        text = _redact_text(self.redactor, str(message))[:_MAX_MESSAGE]
        payload: Dict[str, Any] = dict(metadata or {})
        if exc is not None:
            payload.update(_exception_payload(exc))
        elif sys.exc_info()[1] is not None:
            payload.update(_exception_payload(sys.exc_info()[1]))
        try:
            # A stable signature: volatile detail such as ticker counts must
            # not defeat throttling of the same underlying failure.
            stable = {
                key: payload[key]
                for key in ("symbol", "exchange", "trade_id", "strategy_id",
                            "candidate_id", "step", "path", "status")
                if key in payload
            }
            signature = "{0}|{1}|{2}|{3}".format(
                level, subsystem, text,
                json.dumps(stable, sort_keys=True, default=str))
        except (TypeError, ValueError):  # pragma: no cover - default=str covers
            signature = "{0}|{1}|{2}".format(level, subsystem, text)
        admitted, repeats = self._admit(signature)
        if not admitted:
            return
        if repeats:
            payload["repeat_count"] = repeats + 1
        try:
            metadata_json = _redact_text(
                self.redactor,
                json.dumps(payload, sort_keys=True, default=str))
        except (TypeError, ValueError):  # pragma: no cover - default=str covers
            metadata_json = "{}"
        try:
            _insert_row(self.conn, self.lock, level, subsystem, text,
                        metadata_json)
        except Exception:
            # The file handler below is the fallback; never raise into the
            # caller's path because a log write failed.
            pass
        _write_file(level, subsystem, text, payload)

    def exception(self, subsystem: str, message: str,
                  exc: Optional[BaseException] = None,
                  metadata: Optional[Mapping[str, Any]] = None) -> None:
        self.record("ERROR", subsystem, message, metadata=metadata,
                    exc=exc if exc is not None else sys.exc_info()[1])

    def warning(self, subsystem: str, message: str,
                metadata: Optional[Mapping[str, Any]] = None) -> None:
        self.record("WARNING", subsystem, message, metadata=metadata)

    def error(self, subsystem: str, message: str,
              metadata: Optional[Mapping[str, Any]] = None,
              exc: Optional[BaseException] = None) -> None:
        self.record("ERROR", subsystem, message, metadata=metadata, exc=exc)

    def info(self, subsystem: str, message: str,
             metadata: Optional[Mapping[str, Any]] = None) -> None:
        self.record("INFO", subsystem, message, metadata=metadata)

    def debug(self, subsystem: str, message: str,
              metadata: Optional[Mapping[str, Any]] = None) -> None:
        self.record("DEBUG", subsystem, message, metadata=metadata)


def log_exception(subsystem: str, message: str,
                  exc: Optional[BaseException] = None,
                  metadata: Optional[Mapping[str, Any]] = None) -> None:
    """File-only fallback for callers without a database connection."""
    error = exc if exc is not None else sys.exc_info()[1]
    payload: Dict[str, Any] = dict(metadata or {})
    if error is not None:
        payload.update(_exception_payload(error))
    _write_file("ERROR", str(subsystem or "app")[:80], str(message)[:_MAX_MESSAGE],
                payload)


def _escape_like(value: str) -> str:
    return (value.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_"))


def query(conn: sqlite3.Connection, level: Optional[str] = None,
          subsystem: Optional[str] = None, contains: Optional[str] = None,
          limit: int = 200, since_id: Optional[int] = None,
          redactor: Optional[Redactor] = None) -> Dict[str, Any]:
    """Read back the durable log, newest first.

    ``level`` is a minimum severity: ``WARNING`` returns WARNING, ERROR and
    CRITICAL. The response always carries the effective filters so a caller
    can tell whether it is looking at a complete record.
    """
    clauses = []
    params: list = []
    effective_level = None
    if level:
        candidate = str(level).upper()
        if candidate in _SEVERITY:
            effective_level = candidate
            allowed = LEVELS[_SEVERITY[candidate]:]
            clauses.append("level IN ({0})".format(
                ",".join("?" for _ in allowed)))
            params.extend(allowed)
    if subsystem:
        clauses.append("subsystem = ?")
        params.append(str(subsystem))
    if contains:
        clauses.append("message LIKE ? ESCAPE '\\'")
        params.append("%" + _escape_like(str(contains)) + "%")
    if since_id is not None:
        clauses.append("id > ?")
        params.append(int(since_id))
    try:
        bounded = max(1, min(int(limit), 1_000))
    except (TypeError, ValueError):
        bounded = 200
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        rows = conn.execute(
            "SELECT id, level, subsystem, message, metadata_json, created_at"
            " FROM system_logs" + where +
            " ORDER BY id DESC LIMIT ?", (*params, bounded)).fetchall()
    except sqlite3.Error:
        rows = []
    entries = []
    for row in rows:
        try:
            metadata = json.loads(row[4] or "{}")
        except ValueError:
            metadata = {"raw": row[4]}
        entries.append({
            "id": row[0],
            "level": row[1],
            "subsystem": row[2],
            "message": _redact_text(redactor, str(row[3])),
            "metadata": metadata,
            "created_at": row[5],
        })
    return {
        "logs": entries,
        "returned": len(entries),
        "limit": bounded,
        "filters": {
            "level": effective_level,
            "subsystem": subsystem or None,
            "contains": contains or None,
            "since_id": since_id,
        },
    }


__all__ = [
    "DEFAULT_LOG_PATH", "LEVELS", "LogBook", "configure", "log_exception",
    "query",
]
