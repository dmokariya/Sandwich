"""PowerGate state machine.

Four operational states, one invariant:

    POWER_OFF is refused while any position has status <> 'CLOSED'.

The rule is implemented twice, deliberately:

* pure logic here, so it can be tested without a database;
* a SQLite trigger in the schema, so no caller can bypass it.

``POWER_OFF`` is inert by construction: the package starts no threads, timers,
pollers or scheduled work, and the dashboard has no client-side polling loop.
The process waits on the listening socket and consumes no application CPU.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from enum import Enum
from typing import Dict, Set

from app import db


class Power(str, Enum):
    POWER_OFF = "POWER_OFF"
    POWER_ON = "POWER_ON"
    AUTOTRADER_RUNNING = "AUTOTRADER_RUNNING"
    TAKE_BREAK = "TAKE_BREAK"


class TransitionError(RuntimeError):
    """Raised when a requested transition is not permitted."""


_EDGES: Dict[Power, Set[Power]] = {
    Power.POWER_OFF: {Power.POWER_ON},
    Power.POWER_ON: {Power.POWER_OFF, Power.AUTOTRADER_RUNNING, Power.TAKE_BREAK},
    Power.AUTOTRADER_RUNNING: {Power.POWER_ON, Power.POWER_OFF, Power.TAKE_BREAK},
    Power.TAKE_BREAK: {Power.POWER_ON, Power.POWER_OFF},
}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def next_state(current: Power, target: Power, active_positions: int) -> Power:
    """Pure transition function. Identical transitions are idempotent."""
    if target is current:
        return current
    if target not in _EDGES[current]:
        raise TransitionError(
            "illegal power transition {0} -> {1}".format(current.value, target.value))
    if target is Power.POWER_OFF and active_positions:
        raise TransitionError(
            "POWER_OFF refused: {0} active position(s); close or transfer them "
            "first".format(active_positions))
    return target


def background_workers_allowed(power: Power) -> bool:
    """Only an actively running system may own worker loops."""
    return power is Power.AUTOTRADER_RUNNING


def load(conn: sqlite3.Connection) -> Power:
    row = conn.execute(
        "SELECT app_power_state FROM system_state WHERE id = 1").fetchone()
    if row is None:
        raise RuntimeError("system_state row missing; run db.initialise")
    return Power(row[0])


def transition(conn: sqlite3.Connection, target: Power,
               audit_context: str = "") -> Power:
    """Validate, persist and audit one transition atomically."""
    current = load(conn)
    active = db.active_positions(conn)
    new = next_state(current, target, active)
    if new is current:
        return current

    # The state change and its audit record commit together or not at all.
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE system_state SET app_power_state = ?, updated_at = ?"
            " WHERE id = 1", (new.value, now_iso()))
        details = "{0}->{1}".format(current.value, new.value)
        if audit_context:
            details = "{0} {1}".format(details, audit_context)
        _audit(conn, "R01", "power_gate", details)
        conn.execute("COMMIT")
    except sqlite3.IntegrityError as exc:
        # The schema trigger is the final authority.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise TransitionError(str(exc)) from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return new


def _audit(conn: sqlite3.Connection, rule_id: str, check_name: str,
           details: str) -> None:
    conn.execute(
        "INSERT INTO constitutional_audit_log"
        " (rule_id, check_name, evaluation_result, details)"
        " VALUES (?, ?, 'PASS', ?)", (rule_id, check_name, details))


def mark_boot(conn: sqlite3.Connection) -> None:
    conn.execute(
        "UPDATE system_state SET last_boot_at = ?, shutdown_clean = 0,"
        " updated_at = ? WHERE id = 1", (now_iso(), now_iso()))


def mark_shutdown(conn: sqlite3.Connection, clean: bool) -> None:
    conn.execute(
        "UPDATE system_state SET shutdown_clean = ?, last_shutdown_at = ?,"
        " updated_at = ? WHERE id = 1",
        (1 if clean else 0, now_iso(), now_iso()))


def reconcile(conn: sqlite3.Connection) -> None:
    """Repair impossible combinations left behind by an unclean crash.

    There is one state axis, so the only repair needed is refusing to claim a
    clean shutdown when the previous process died.
    """
    mark_boot(conn)
