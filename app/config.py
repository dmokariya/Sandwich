"""Runtime configuration for Sandwich.

Precedence: process environment > `.env` file > defaults. Stdlib only.

The listening port is a constitutional constant. ``APP_PORT`` must be ``6262``;
any other value is refused at load time. The server never falls back to another
port when 6262 is busy.
"""
from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass
from typing import Dict, Optional

from app.redaction import Redactor

ROOT = pathlib.Path(__file__).resolve().parents[1]
REQUIRED_PORT = 6262
DEFAULT_HOST = "127.0.0.1"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_BACKUP_DIR = "~/Dashboard/TradingBackups/Sandwich"


class ConfigError(RuntimeError):
    """Raised when an environment value would violate the runtime contract."""


def read_env_file(path: pathlib.Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    db_path: pathlib.Path
    manifest_path: pathlib.Path
    static_dir: pathlib.Path
    backup_dir: pathlib.Path
    environment: Dict[str, str]

    @property
    def redactor(self) -> Redactor:
        return Redactor.from_environment(self.environment)


def _resolve_path(raw: str) -> pathlib.Path:
    path = pathlib.Path(raw).expanduser()
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


def load_settings(env_path: Optional[pathlib.Path] = None,
                  environ: Optional[Dict[str, str]] = None) -> Settings:
    """Load and validate settings.

    ``environ`` is injectable so tests never depend on the caller's shell.
    """
    file_env = read_env_file(env_path or (ROOT / ".env"))
    env = dict(file_env)
    env.update(os.environ if environ is None else environ)

    host = env.get("APP_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
    if host not in LOOPBACK_HOSTS:
        raise ConfigError(
            "APP_HOST must be loopback ({0}), got {1!r}".format(
                ", ".join(sorted(LOOPBACK_HOSTS)), host))

    raw_port = env.get("APP_PORT", str(REQUIRED_PORT)).strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ConfigError("APP_PORT is not an integer: {0!r}".format(raw_port)) from exc
    if port != REQUIRED_PORT:
        raise ConfigError(
            "APP_PORT must be {0}; refusing to bind to {1}. Sandwich never "
            "falls back to another port.".format(REQUIRED_PORT, port))

    db_path = _resolve_path(env.get("APP_DB_PATH", "data/sandwich.db"))
    backup_dir = _resolve_path(env.get("BACKUP_DIR", DEFAULT_BACKUP_DIR))

    return Settings(
        host=host,
        port=port,
        db_path=db_path,
        manifest_path=ROOT / "protected.manifest.json",
        static_dir=ROOT / "app" / "static",
        backup_dir=backup_dir,
        environment=env,
    )
