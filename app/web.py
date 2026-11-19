"""Loopback HTTP shell bound to 127.0.0.1:6262.

Stdlib only. The server handles a request in a short-lived thread and then
returns to ``accept``. It starts no timers, pollers or worker loops, so
``POWER_OFF`` is genuinely idle.
"""
from __future__ import annotations

import errno
import json
import pathlib
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional

from app import db, state
from app.config import Settings

MAX_BODY_BYTES = 4096


class PortInUseError(RuntimeError):
    """6262 is taken; Sandwich refuses to move to another port."""


class Context:
    def __init__(self, conn: sqlite3.Connection, settings: Settings,
                 integrity: Dict[str, object]) -> None:
        self.conn = conn
        self.settings = settings
        self.integrity = integrity
        # The HTTP server is threaded and shares one SQLite connection. Reads
        # and writes are serialized so a transition can never interleave.
        self.lock = threading.Lock()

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

    def set_state(self, target: str) -> Dict[str, object]:
        with self.lock:
            new = state.transition(self.conn, state.Power(target))
            result = self._snapshot_unlocked()
            result["transitioned_to"] = new.value
            return result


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

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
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
