"""Loopback HTTP shell bound to 127.0.0.1:6262.

Stdlib only. The server handles a request in a short-lived thread and then
returns to ``accept``. It starts no timers, pollers or worker loops, so
``POWER_OFF`` is genuinely idle.
"""
from __future__ import annotations

import datetime as dt
import errno
import ipaddress
import json
import pathlib
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple

from app import db, state
from app.config import Settings

MAX_BODY_BYTES = 4096
POWERSTATION_TARGETS = frozenset({"POWER_ON", "POWER_OFF"})


class PortInUseError(RuntimeError):
    """6262 is taken; Sandwich refuses to move to another port."""


class PowerRequestError(ValueError):
    """Malformed or unauthorised PowerStation payload."""


def is_loopback_address(host: str) -> bool:
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return False


def _utc_timestamp(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PowerRequestError("timestamp_utc is required")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise PowerRequestError("timestamp_utc is not ISO-8601") from exc
    if stamp.tzinfo is None or stamp.utcoffset() != dt.timedelta(0):
        raise PowerRequestError("timestamp_utc must be UTC")
    return stamp.astimezone(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def validate_power_request(payload: Dict[str, object]) -> Tuple[state.Power, str]:
    if not isinstance(payload, dict):
        raise PowerRequestError("body must be an object")
    if payload.get("source") != "POWERSTATION":
        raise PowerRequestError("source must be POWERSTATION")
    target_raw = payload.get("target_state")
    if not isinstance(target_raw, str) or target_raw not in POWERSTATION_TARGETS:
        raise PowerRequestError("target_state must be POWER_ON or POWER_OFF")
    return state.Power(target_raw), _utc_timestamp(payload.get("timestamp_utc"))


class ResourceRegistry:
    """Owns resources that must be severed before POWER_OFF completes."""

    def __init__(self) -> None:
        self._entries: List[Tuple[str, Callable[[], None]]] = []

    def register(self, name: str, closer: Callable[[], None]) -> None:
        if not callable(closer):
            raise ValueError("resource closer must be callable")
        self._entries.append((name, closer))

    def teardown(self) -> List[str]:
        failures: List[str] = []
        entries, self._entries = self._entries, []
        for name, closer in entries:
            try:
                closer()
            except Exception:
                failures.append(name)
        return failures

    def __len__(self) -> int:
        return len(self._entries)


class Context:
    def __init__(self, conn: sqlite3.Connection, settings: Settings,
                 integrity: Dict[str, object]) -> None:
        self.conn = conn
        self.settings = settings
        self.integrity = integrity
        # The HTTP server is threaded and shares one SQLite connection. Reads
        # and writes are serialized so a transition can never interleave.
        self.lock = threading.Lock()
        self.resources = ResourceRegistry()

    def snapshot(self) -> Dict[str, object]:
        with self.lock:
            return self._snapshot_unlocked()

    def _snapshot_unlocked(self) -> Dict[str, object]:
        current = state.load(self.conn)
        return {
            "app": "Sandwich",
            "version": "0.1.0",
            "mode": "SCAFFOLD_ONLY",
            "generated_at": state.now_iso(),
            "port": self.settings.port,
            "state": {
                "app_power_state": current.value,
                "workers_allowed": state.background_workers_allowed(current),
            },
            "counts": db.counts(self.conn),
            "pragmas": db.pragma_state(self.conn),
            "integrity": self.integrity,
            "backup_dir": str(self.settings.backup_dir),
        }

    def set_state(self, target: str, audit_context: str = "") -> Dict[str, object]:
        with self.lock:
            new = state.transition(
                self.conn, state.Power(target), audit_context=audit_context)
            failures: List[str] = []
            if new is state.Power.POWER_OFF:
                failures = self.resources.teardown()
            result = self._snapshot_unlocked()
            result["transitioned_to"] = new.value
            result["resources_torn_down"] = (
                new is state.Power.POWER_OFF and not failures)
            result["resource_failures"] = failures
            return result

    def register_resource(self, name: str, closer: Callable[[], None]) -> None:
        self.resources.register(name, closer)


def _handler_for(ctx: Context, index_html: bytes):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Sandwich/0.1"
        sys_version = ""

        def log_message(self, fmt, *args):
            return  # keep the console quiet; logs belong in SQLite

        def _json(self, status: int, payload: Dict[str, object]) -> None:
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> Dict[str, object]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("invalid body length")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("body must be an object")
            return data

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(index_html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'unsafe-inline'; "
                    "script-src 'unsafe-inline'")
                self.end_headers()
                self.wfile.write(index_html)
                return
            if path == "/api/snapshot":
                self._json(HTTPStatus.OK, ctx.snapshot())
                return
            if path == "/api/health":
                snap = ctx.snapshot()
                self._json(HTTPStatus.OK, {
                    "ok": True,
                    "app": "Sandwich",
                    "port": ctx.settings.port,
                    "mode": snap["mode"],
                    "integrity": ctx.integrity,
                    "state": snap["state"],
                })
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def _power_state(self, ctx: Context) -> None:
            host = self.client_address[0] if self.client_address else ""
            if not is_loopback_address(host):
                self._json(HTTPStatus.FORBIDDEN, {
                    "status": "REJECTED",
                    "error": "FORBIDDEN: loopback only",
                })
                return
            try:
                body = self._body()
                target, timestamp = validate_power_request(body)
            except PowerRequestError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {
                    "status": "REJECTED", "error": "BAD_REQUEST",
                    "detail": str(exc)})
                return
            except (ValueError, KeyError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {
                    "status": "REJECTED", "error": "BAD_REQUEST",
                    "detail": str(exc)})
                return
            previous = state.load(ctx.conn)
            try:
                snap = ctx.set_state(
                    target.value,
                    audit_context="source=POWERSTATION timestamp_utc={0}".format(
                        timestamp))
                self._json(HTTPStatus.OK, {
                    "status": "ACCEPTED",
                    "previous_state": previous.value,
                    "current_state": snap["state"]["app_power_state"],
                    "timestamp_utc": timestamp,
                    "resources_torn_down": snap.get(
                        "resources_torn_down", False),
                })
            except state.TransitionError as exc:
                current = state.load(ctx.conn)
                active = db.active_positions(ctx.conn)
                if target is state.Power.POWER_OFF and active:
                    error = ("INVARIANT_VIOLATION: Cannot enter POWER_OFF "
                             "with active positions.")
                elif target is state.Power.POWER_OFF:
                    error = "INVARIANT_VIOLATION: {0}".format(exc)
                else:
                    error = "INVALID_TRANSITION: {0}".format(exc)
                self._json(HTTPStatus.CONFLICT, {
                    "status": "REJECTED",
                    "current_state": current.value,
                    "error": error,
                })
            except sqlite3.Error as exc:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {
                    "status": "REJECTED",
                    "current_state": state.load(ctx.conn).value,
                    "error": "DATABASE: {0}".format(exc),
                })

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/api/power/state":
                self._power_state(ctx)
                return
            if path != "/api/state":
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            try:
                body = self._body()
                target = str(body.get("target", ""))
                self._json(HTTPStatus.OK, ctx.set_state(target))
            except state.TransitionError as exc:
                self._json(HTTPStatus.CONFLICT, {
                    "error": "transition_refused", "detail": str(exc)})
            except (ValueError, KeyError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {
                    "error": "bad_request", "detail": str(exc)})
            except sqlite3.Error as exc:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {
                    "error": "database", "detail": str(exc)})

    return Handler


def build_server(settings: Settings, ctx: Context) -> ThreadingHTTPServer:
    index_path = pathlib.Path(settings.static_dir) / "index.html"
    index_html = index_path.read_bytes()
    try:
        server = ThreadingHTTPServer(
            (settings.host, settings.port), _handler_for(ctx, index_html))
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, errno.EACCES):
            raise PortInUseError(
                "port {0} is busy; Sandwich refuses to fall back to another "
                "port".format(settings.port)) from exc
        raise
    server.daemon_threads = True
    return server


def port_is_busy(settings: Settings) -> Optional[str]:
    """Return a reason string when 6262 cannot be bound, else ``None``."""
    import socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((settings.host, settings.port))
    except OSError as exc:
        return str(exc)
    finally:
        probe.close()
    return None
