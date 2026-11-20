"""Loopback HTTP shell bound to 127.0.0.1:6262.

Stdlib only. The server handles a request in a short-lived thread and then
returns to ``accept``. The only loop is one SSE response bound to a single
client connection, which closes in ``POWER_OFF``. No timers, pollers or worker
loops are started, so ``POWER_OFF`` is genuinely idle.
"""
from __future__ import annotations

import datetime as dt
import errno
import ipaddress
import json
import pathlib
import queue
import sqlite3
import threading
import urllib.parse
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple

from app import db, logbook, state
from app.config import Settings
from app.domain import intelligence, sentinel, strategies, venues
from app.engine import bootstrap, funnel, horology, learning, pipeline, scorecard
from app.domain import wallet as wallet_module

MAX_BODY_BYTES = 4096
POWERSTATION_TARGETS = frozenset({"POWER_ON", "POWER_OFF"})
STATIC_ASSETS = {
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


class PortInUseError(RuntimeError):
    """6262 is taken; Sandwich refuses to move to another port."""


def format_micro_usdt(value: object) -> Optional[str]:
    """Render integer micro-USDT as an exact decimal string, never a float."""
    if value is None:
        return None
    try:
        micro = int(value)
    except (TypeError, ValueError):
        return None
    text = format(Decimal(micro) / Decimal(1_000_000), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _cap_text(micro: object) -> Optional[str]:
    text = format_micro_usdt(micro)
    if text is None:
        return None
    return text if "." in text else text + ".0"


class PowerRequestError(ValueError):
    """Malformed or unauthorised PowerStation payload."""


def is_loopback_address(host: str) -> bool:
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return False


def is_loopback_origin(origin: str) -> bool:
    """Accept same-origin browser control only; machine callers omit Origin."""
    try:
        host = urllib.parse.urlsplit(origin).hostname or ""
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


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


def _iso_utc(value: dt.datetime) -> str:
    stamp = value
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_utc(value: object) -> Optional[dt.datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def validate_power_request(payload: Dict[str, object]) -> Tuple[state.Power, str]:
    if not isinstance(payload, dict):
        raise PowerRequestError("body must be an object")
    if payload.get("source") != "POWERSTATION":
        raise PowerRequestError("source must be POWERSTATION")
    target_raw = payload.get("target_state")
    if not isinstance(target_raw, str) or target_raw not in POWERSTATION_TARGETS:
        raise PowerRequestError("target_state must be POWER_ON or POWER_OFF")
    return state.Power(target_raw), _utc_timestamp(payload.get("timestamp_utc"))


def _position_window(metadata: Dict[str, object], opened_at: object,
                     expiry_at: object, now: dt.datetime) -> Dict[str, object]:
    """Article IX exit window for one open leg, or nulls when unavailable.

    The hard exit is ``min(opened_at + family cap, expiry - 15 minutes)``.
    Nothing is invented: an unknown strategy or expiry yields nulls.
    """
    payload: Dict[str, object] = {
        "max_hold_minutes": None,
        "expiry_at": expiry_at,
        "exit_at_utc": None,
        "exit_rule": None,
        "seconds_to_exit": None,
        "minutes_to_settlement": None,
        "r_plan_micro_usdt": metadata.get("r_plan_micro_usdt"),
    }
    try:
        spec = strategies.get_strategy(str(metadata.get("strategy_id") or ""))
    except strategies.StrategyError:
        return payload
    payload["max_hold_minutes"] = spec.max_hold_minutes
    opened = _parse_utc(opened_at)
    expiry = _parse_utc(expiry_at)
    if opened is None or expiry is None:
        return payload
    cap_at = opened + dt.timedelta(minutes=spec.max_hold_minutes)
    buffer_at = expiry - horology.EXPIRY_BUFFER
    exit_at = min(cap_at, buffer_at)
    payload.update({
        "expiry_at": _iso_utc(expiry),
        "exit_at_utc": _iso_utc(exit_at),
        "exit_rule": ("FAMILY_CAP" if cap_at <= buffer_at
                      else "EXPIRY_BUFFER"),
        "seconds_to_exit": max(0, int((exit_at - now).total_seconds())),
        "minutes_to_settlement": max(
            0, int((expiry - now).total_seconds() // 60)),
    })
    return payload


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
        # and writes are serialized so a transition can never interleave. The
        # lock is re-entrant so it can also be handed to the orchestrator.
        self.lock = threading.RLock()
        self.log = logbook.LogBook(
            conn, self.lock, redactor=settings.redactor)
        self.resources = ResourceRegistry()
        self.events: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=64)
        self.market: Optional[object] = None
        self.lifecycle: Optional[Callable[[state.Power], None]] = None

    def attach_market(self, market: object) -> None:
        """Attach the live market owner (orchestrator); optional by design."""
        self.market = market

    def attach_lifecycle(self, hook: Callable[[state.Power], None]) -> None:
        """Bind the PowerGate transition to the orchestrator lifecycle."""
        if not callable(hook):
            raise ValueError("lifecycle hook must be callable")
        self.lifecycle = hook

    def current_power(self) -> state.Power:
        with self.lock:
            return state.load(self.conn)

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
                "workers": getattr(self.market, "worker_count", 0),
            },
            "counts": db.counts(self.conn),
            "pragmas": db.pragma_state(self.conn),
            "integrity": self.integrity,
            "backup_dir": str(self.settings.backup_dir),
            "regime": self.latest_regime(),
        }

    def latest_regime(self) -> Dict[str, object]:
        primary = getattr(self.market, "primary_symbol", None)
        row = None
        if primary:
            row = self.conn.execute(
                "SELECT instrument_symbol, status, regime_id,"
                " indicators_json, evaluated_at FROM market_regime_history"
                " WHERE instrument_symbol = ?"
                " ORDER BY evaluated_at DESC, id DESC LIMIT 1",
                (primary,)).fetchone()
        if row is None:
            row = self.conn.execute(
                "SELECT instrument_symbol, status, regime_id,"
                " indicators_json, evaluated_at FROM market_regime_history"
                " ORDER BY evaluated_at DESC, id DESC LIMIT 1").fetchone()
        if row is None:
            return {
                "instrument_symbol": primary,
                "status": "INSUFFICIENT_DATA", "regime_id": None,
                "adx": None, "bbw_percentile": None,
                "diagnostic": {
                    "code": "NO_BARS",
                    "missing": ["closed_5m_bars"],
                    "detail": "No closed 5-minute bar has been evaluated yet.",
                    "action": ("Start the engine and wait for the first closed "
                               "bar (up to 5 minutes)."),
                },
            }
        try:
            indicators = json.loads(row[3] or "{}")
        except ValueError:
            indicators = {}
        return {
            "instrument_symbol": row[0],
            "status": row[1], "regime_id": row[2],
            "adx": indicators.get("adx"),
            "bbw_percentile": indicators.get("bbw_percentile"),
            "diagnostic": indicators.get("diagnostic"),
            "evaluated_at": row[4],
        }

    def telemetry(self) -> Dict[str, object]:
        """Read-only operational telemetry for the fixed status bar."""
        with self.lock:
            return self._telemetry_unlocked()

    def _telemetry_unlocked(self) -> Dict[str, object]:
        if self.market is not None:
            provider = getattr(self.market, "telemetry_snapshot", None)
            if callable(provider):
                try:
                    payload = provider()
                    if isinstance(payload, dict):
                        return payload
                except Exception as exc:
                    self.log.exception(
                        "telemetry", "market telemetry provider failed", exc)
        return self._fallback_telemetry_unlocked()

    def _fallback_telemetry_unlocked(self) -> Dict[str, object]:
        """State-only telemetry: no live feed, no invented ticks."""
        now = dt.datetime.now(dt.timezone.utc)
        power = state.load(self.conn)
        row = self.conn.execute(
            "SELECT balance_micro_usdt FROM account_balances"
            " WHERE account_id = ? AND currency = ?",
            ("PAPER_TRADING_MAIN", "USDT")).fetchone()
        balance = int(row[0]) if row is not None and row[0] is not None else None
        caps = sentinel.SentinelConfig()
        regime = self.latest_regime()
        try:
            daily = pipeline.daily_trade_count(self.conn, now)
        except Exception:
            daily = 0
        return {
            "generated_at": state.now_iso(),
            "engine": {
                "power": power.value,
                "autotrader": ("RUNNING" if power is state.Power.AUTOTRADER_RUNNING
                               else "STOPPED"),
                "paper_balance_micro_usdt": balance,
                "paper_balance_text": format_micro_usdt(balance),
            },
            "feed": {
                "status": "OFFLINE", "pulse": 0, "latency_ms": None, "io": 0,
                "subscriptions": {
                    "channels": {}, "ticker_symbols": 0,
                    "l2_symbols": 0, "candle_symbols": 0,
                },
            },
            "ring": {
                "btc_bars": 0, "eth_bars": 0, "sol_bars": 0, "xrp_bars": 0,
                "capacity": 2016, "warmup": "PENDING",
            },
            "scan": {
                "state": "IDLE",
                "seconds_left": (-int(now.timestamp())) % 300,
                "regime_id": regime.get("regime_id"),
                "regime_status": regime.get("status"),
                "regime_code": (regime.get("diagnostic") or {}).get("code"),
                "diagnostic": regime.get("diagnostic"),
                "underlyings": {},
            },
            "caps": {
                "open_positions": int(self.conn.execute(
                    "SELECT COUNT(DISTINCT trade_id) FROM positions"
                    " WHERE status <> 'CLOSED'").fetchone()[0]),
                "open_positions_limit": caps.max_positions,
                "daily_trades": daily,
                "daily_limit": pipeline.DAILY_CEILING,
                "daily_day": funnel.ist_day(now),
                "daily_timezone": "Asia/Kolkata",
                "net_vega_micro_usdt": None,
                "net_vega_text": None,
                "vega_cap_text": _cap_text(caps.vega_cap_micro_usdt),
            },
            "funnel": funnel.snapshot(self.conn, now),
            "capabilities": {},
            "events": [],
        }

    def buckets(self) -> Dict[str, object]:
        with self.lock:
            return self._buckets_unlocked()

    def _buckets_unlocked(self) -> Dict[str, object]:
        rows = self.conn.execute(
            "SELECT strategy_id, regime_id, experience_score, wins_counter,"
            " losses_counter, total_promotions, total_demotions, updated_at"
            " FROM strategy_regime_matrix ORDER BY strategy_id, regime_id"
        ).fetchall()
        result = []
        for row in rows:
            n = self.conn.execute(
                "SELECT COUNT(*) FROM score_events WHERE strategy_id=?"
                " AND regime_id=?", (row[0], row[1])).fetchone()[0]
            last = self.conn.execute(
                "SELECT r_multiple_x10000 FROM score_events WHERE strategy_id=?"
                " AND regime_id=? ORDER BY id DESC LIMIT 1",
                (row[0], row[1])).fetchone()
            diag = scorecard.diagnostics_for(self.conn, row[0], row[1])
            result.append({
                "strategy_id": row[0], "regime_id": row[1],
                "score": row[2], "wins": row[3], "losses": row[4],
                "promotions": row[5], "demotions": row[6],
                "updated_at": row[7], "n": n,
                "lcb": None if diag.lcb_95 is None else str(diag.lcb_95),
                "last_r": (None if last is None or last[0] is None
                           else str(Decimal(last[0]) / Decimal(10000))),
            })
        return {"buckets": result}

    def positions(self) -> Dict[str, object]:
        with self.lock:
            return self._positions_unlocked()

    def _positions_unlocked(self) -> Dict[str, object]:
        rows = self.conn.execute(
            "SELECT p.reference, p.trade_id, p.instrument_symbol, p.underlying,"
            " p.instrument_type, p.status, p.quantity, p.entry_price_micro_usdt,"
            " p.metadata_json, p.opened_at, p.fees_micro_usdt,"
            " p.funding_micro_usdt, p.premium_micro_usdt, p.pnl_micro_usdt,"
            " i.expiry_at, t.r_contract_micro_usdt, p.entry_price_paise,"
            " p.settlement_currency"
            " FROM positions p"
            " LEFT JOIN instruments i"
            "   ON i.instrument_symbol = p.instrument_symbol"
            " LEFT JOIN trade_risk t ON t.trade_id = p.trade_id"
            " WHERE p.status <> 'CLOSED' ORDER BY p.id DESC").fetchall()
        now = dt.datetime.now(dt.timezone.utc)
        result = []
        for row in rows:
            try:
                metadata = json.loads(row[8] or "{}")
            except ValueError:
                metadata = {}
            window = _position_window(
                metadata, row[9], row[14] or metadata.get("expiry_at"), now)
            result.append({
                "reference": row[0], "trade_id": row[1],
                "instrument_symbol": row[2], "underlying": row[3],
                "option_type": row[4], "status": row[5],
                "instrument_class": ("OPTION" if row[4] in ("CALL", "PUT")
                                     else row[4]),
                "quantity": row[6], "entry_price_micro_usdt": row[7],
                "entry_price_paise": row[16],
                "settlement_currency": row[17],
                "native_inr": (str(row[17] or "").upper() == "INR"),
                "strategy_id": metadata.get("strategy_id", ""),
                "regime_id": metadata.get("regime_id", ""),
                "opened_at": row[9],
                "fees_micro_usdt": row[10],
                "funding_micro_usdt": row[11],
                "premium_micro_usdt": row[12],
                "pnl_micro_usdt": row[13],
                "r_contract_micro_usdt": row[15],
                "window": window,
            })
        return {"positions": result}

    def trades(self) -> Dict[str, object]:
        with self.lock:
            return self._trades_unlocked()

    def _trades_unlocked(self) -> Dict[str, object]:
        """Closed parents with the authoritative post-cost R classification."""
        rows = self.conn.execute(
            "SELECT trade_id, strategy_id, regime_id, outcome, score_delta,"
            " net_pnl_micro_usdt, r_multiple_x10000, created_at"
            " FROM score_events ORDER BY id DESC LIMIT 50").fetchall()
        identifiers = [row[0] for row in rows]
        costs: Dict[str, Dict[str, int]] = {}
        if identifiers:
            marks = ",".join("?" for _ in identifiers)
            for (trade_id, metadata_json, fees, funding) in self.conn.execute(
                    "SELECT trade_id, metadata_json, fees_micro_usdt,"
                    " funding_micro_usdt FROM positions"
                    " WHERE trade_id IN ({0})".format(marks), identifiers):
                try:
                    metadata = json.loads(metadata_json or "{}")
                except ValueError:
                    metadata = {}
                bucket = costs.setdefault(
                    trade_id, {"fees": 0, "funding": 0, "r_plan": 0})
                bucket["fees"] += int(fees or 0)
                bucket["funding"] += int(funding or 0)
                r_plan = metadata.get("r_plan_micro_usdt")
                if isinstance(r_plan, int) and not isinstance(r_plan, bool):
                    bucket["r_plan"] = max(bucket["r_plan"], r_plan)
        result = []
        for row in rows:
            cost = costs.get(row[0], {"fees": 0, "funding": 0, "r_plan": 0})
            result.append({
                "trade_id": row[0], "strategy_id": row[1],
                "regime_id": row[2], "outcome": row[3],
                "score_delta": row[4], "net_pnl_micro_usdt": row[5],
                "r_i": (None if row[6] is None
                        else str(Decimal(row[6]) / Decimal(10000))),
                "r_plan_micro_usdt": cost["r_plan"] or None,
                "fees_micro_usdt": cost["fees"],
                "funding_micro_usdt": cost["funding"],
                "closed_at": row[7],
            })
        return {"trades": result}

    def risk(self) -> Dict[str, object]:
        with self.lock:
            return self._risk_unlocked()

    def _risk_unlocked(self) -> Dict[str, object]:
        summary = {"APPROVE": 0, "VETO": 0}
        for verdict, count in self.conn.execute(
                "SELECT verdict, COUNT(*) FROM risk_events GROUP BY verdict"):
            summary[str(verdict)] = int(count)
        events = [
            {"gate_id": row[0], "verdict": row[1], "reason": row[2],
             "candidate_id": row[3], "cost_model_version": row[4],
             "created_at": row[5]}
            for row in self.conn.execute(
                "SELECT gate_id, verdict, reason, candidate_id,"
                " cost_model_version, created_at FROM risk_events"
                " ORDER BY id DESC LIMIT 50")]
        logs = []
        for row in self.conn.execute(
                "SELECT level, subsystem, message, metadata_json, created_at"
                " FROM system_logs ORDER BY id DESC LIMIT 50"):
            try:
                metadata = json.loads(row[3] or "{}")
            except ValueError:
                metadata = {"raw": row[3]}
            logs.append({
                "level": row[0], "subsystem": row[1], "message": row[2],
                "metadata": metadata, "created_at": row[4],
            })
        return {"summary": summary, "events": events, "logs": logs}

    def logs(self, level: Optional[str] = None,
             subsystem: Optional[str] = None,
             contains: Optional[str] = None,
             limit: int = 200,
             since_id: Optional[int] = None) -> Dict[str, object]:
        """Filtered read of the durable operational log."""
        with self.lock:
            return logbook.query(
                self.conn, level=level, subsystem=subsystem,
                contains=contains, limit=limit, since_id=since_id,
                redactor=self.settings.redactor)

    def ledger(self) -> Dict[str, object]:
        with self.lock:
            return self._ledger_unlocked()
    def _ledger_unlocked(self) -> Dict[str, object]:
        entries = [
            {"entry_type": row[0], "currency": row[1],
             "amount_micro_usdt": row[2], "amount_paise": row[3],
             "balance_after_micro_usdt": row[4],
             "description": row[5], "created_at": row[6]}
            for row in self.conn.execute(
                "SELECT entry_type, currency, amount_micro_usdt, amount_paise,"
                " balance_after_micro_usdt, description, created_at"
                " FROM ledger_entries ORDER BY id DESC LIMIT 50")]
        funding = [
            {"instrument_symbol": row[0], "funding_at": row[1],
             "funding_rate_e8": row[2], "mark_price_micro_usdt": row[3],
             "index_price_micro_usdt": row[4]}
            for row in self.conn.execute(
                "SELECT instrument_symbol, funding_at, funding_rate_e8,"
                " mark_price_micro_usdt, index_price_micro_usdt"
                " FROM funding_rates ORDER BY funding_at DESC LIMIT 20")]
        return {"entries": entries, "funding": funding}

    def finance(self) -> Dict[str, object]:
        """Statutory reference rate, equity curve, TDS reserve and FX history."""
        with self.lock:
            return self._finance_unlocked()

    def _finance_unlocked(self) -> Dict[str, object]:
        row = self.conn.execute(
            "SELECT config_value, updated_at FROM system_config"
            " WHERE config_key = ?",
            ("USDT_INR_REFERENCE_RATE_PAISE",)).fetchone()
        configured = None
        if row is not None:
            try:
                configured = int(str(row[0]).strip())
            except (TypeError, ValueError):
                configured = None
        rate = bootstrap.usdt_inr_reference_rate_paise(self.conn)
        reference = {
            "pair": "USDT/INR",
            "rate_paise": rate,
            "rate_text": "INR {0:.2f}".format(rate / 100.0),
            "source": ("system_config" if configured and configured > 0
                       else "frozen_fallback"),
            "fallback_paise": bootstrap.DEFAULT_USDT_INR_PAISE,
            "updated_at": None if row is None else row[1],
        }
        equity = [
            {"snapshot_date": row[0], "cash_micro_usdt": row[1],
             "unrealized_pnl_micro_usdt": row[2], "equity_micro_usdt": row[3]}
            for row in self.conn.execute(
                "SELECT snapshot_date, cash_micro_usdt,"
                " unrealized_pnl_micro_usdt, equity_micro_usdt"
                " FROM account_equity_snapshots"
                " ORDER BY snapshot_date ASC LIMIT 90")]
        tax_reserve = [
            {"trade_id": row[0], "currency": row[1],
             "amount_micro_usdt": row[2], "amount_paise": row[3],
             "rate_e8": row[4], "basis": row[5], "created_at": row[6]}
            for row in self.conn.execute(
                "SELECT trade_id, currency, amount_micro_usdt, amount_paise,"
                " rate_e8, basis, created_at FROM tax_reserve_entries"
                " ORDER BY id DESC LIMIT 50")]
        conversions = [
            {"conversion_id": row[0], "from_currency": row[1],
             "to_currency": row[2], "rate_e8": row[3],
             "amount_from_micro_usdt": row[4], "amount_to_paise": row[5],
             "reference": row[6], "converted_at": row[7]}
            for row in self.conn.execute(
                "SELECT conversion_id, from_currency, to_currency, rate_e8,"
                " amount_from_micro_usdt, amount_to_paise, reference,"
                " converted_at FROM fx_conversions"
                " ORDER BY converted_at DESC LIMIT 20")]
        return {
            "reference": reference,
            "equity": equity,
            "tax_reserve": tax_reserve,
            "fx_conversions": conversions,
        }

    def chain(self) -> Dict[str, object]:
        with self.lock:
            return self._chain_unlocked()

    def _chain_unlocked(self) -> Dict[str, object]:
        if self.market is None:
            return {"status": "NO_LIVE_FEED", "expiry_at": None,
                    "strikes": []}
        try:
            return self.market.chain_snapshot()
        except Exception as exc:
            self.log.exception("web", "chain snapshot failed", exc)
            return {"status": "NO_LIVE_FEED", "expiry_at": None,
                    "strikes": []}

    def intelligence(self) -> Dict[str, object]:
        """Directional assessments, capability matrix and the live funnel."""
        with self.lock:
            return self._intelligence_unlocked()

    def _intelligence_unlocked(self) -> Dict[str, object]:
        assessments = [
            {
                "instrument_symbol": row[0], "underlying": row[1],
                "candle_open_at": row[2], "state": row[3],
                "confidence": row[4], "score": row[5],
                "observations": json.loads(row[6] or "[]"),
                "indicators": json.loads(row[7] or "{}"),
                "higher_timeframe": json.loads(row[8] or "{}"),
                "bars": row[9],
            }
            for row in self.conn.execute(
                "SELECT instrument_symbol, underlying, candle_open_at, state,"
                " confidence, score, observations_json, indicators_json,"
                " higher_timeframe_json, bars FROM market_assessments"
                " ORDER BY candle_open_at DESC LIMIT 24")]
        capabilities = []
        try:
            capabilities = [
                {
                    "instrument_class": row[0], "underlying": row[1],
                    "quote_currency": row[2], "status": row[3],
                    "symbols": row[4], "captured_at": row[5],
                }
                for row in self.conn.execute(
                    "SELECT instrument_class, underlying, quote_currency,"
                    " CASE WHEN SUM(status = 'IMPLEMENTED') > 0"
                    "      THEN 'IMPLEMENTED' ELSE MAX(status) END,"
                    " COUNT(*), MAX(captured_at)"
                    " FROM instrument_capabilities"
                    " GROUP BY instrument_class, underlying, quote_currency"
                    " ORDER BY instrument_class, underlying")]
        except Exception as exc:
            self.log.exception(
                "web", "instrument capability read failed", exc)
            capabilities = []
        return {
            "assessments": assessments,
            "capabilities": capabilities,
            "funnel": funnel.snapshot(self.conn),
            "states": list(intelligence.STATES),
        }

    def wallet(self) -> Dict[str, object]:
        with self.lock:
            rate = bootstrap.usdt_inr_reference_rate_paise(self.conn)
            balances = [
                {"wallet_id": row[0], "exchange": row[1], "currency": row[2],
                 "atomic_scale": row[3], "holding_units": row[4],
                 "available_units": row[5], "reserved_units": row[6],
                 "updated_at": row[7]}
                for row in self.conn.execute(
                    "SELECT wallet_id, exchange, currency, atomic_scale,"
                    " holding_units, available_units, reserved_units,"
                    " updated_at FROM wallet_balances"
                    " ORDER BY exchange, currency")]
            ledger = [
                {"id": row[0], "entry_type": row[1], "exchange": row[2],
                 "currency": row[3], "delta_units": row[4],
                 "units_after": row[5], "reference": row[6],
                 "created_at": row[7]}
                for row in self.conn.execute(
                    "SELECT id, entry_type, exchange, currency, delta_units,"
                    " units_after, reference, created_at FROM wallet_ledger"
                    " ORDER BY id DESC LIMIT 100")]
            prices = {}
            market = self.market
            if market is not None:
                for symbol, ticker in getattr(market, "tickers", {}).items():
                    if ticker.index_price_micro_usdt <= 0:
                        continue
                    underlying = venues.underlying_for(symbol)
                    if underlying and underlying not in prices:
                        prices[underlying] = ticker.index_price_micro_usdt
            try:
                valuation = wallet_module.consolidated_valuation(
                    self.conn, prices, rate)
            except Exception as exc:
                self.log.exception("wallet", "wallet valuation failed", exc)
                valuation = {"total_paise": 0, "items": [],
                             "missing_marks": []}
            try:
                recon = wallet_module.reconciliation(
                    self.conn, rate,
                    tickers=getattr(market, "tickers", None)
                    if market is not None else None,
                    underlying_marks=prices)
            except Exception as exc:
                self.log.exception("wallet", "wallet reconciliation failed", exc)
                recon = {"reconciled": False}
            return {"rate_paise": rate, "balances": balances,
                    "ledger": ledger, "valuation": valuation,
                    "reconciliation": recon}

    def learning(self) -> Dict[str, object]:
        with self.lock:
            return learning.snapshot(self.conn)

    def opportunities(self) -> Dict[str, object]:
        with self.lock:
            rows = [
                {"candidate_id": row[0], "strategy_id": row[1],
                 "instrument_symbol": row[2], "exchange": row[3],
                 "underlying": row[4], "assessment_state": row[5],
                 "confidence": row[6], "rank_score": row[7],
                 "eligible": row[8], "reason": row[9], "created_at": row[10]}
                for row in self.conn.execute(
                    "SELECT candidate_id, strategy_id, instrument_symbol,"
                    " exchange, underlying, assessment_state, confidence,"
                    " rank_score, eligible, reason, created_at"
                    " FROM opportunity_events ORDER BY id DESC LIMIT 200")]
            return {"opportunities": rows}

    def exchanges(self) -> Dict[str, object]:
        with self.lock:
            rows = [
                {"exchange": row[0], "status": row[1], "last_ok_at": row[2],
                 "last_error_at": row[3], "last_error": row[4],
                 "consecutive_failures": row[5], "instruments_seen": row[6],
                 "updated_at": row[7]}
                for row in self.conn.execute(
                    "SELECT exchange, status, last_ok_at, last_error_at,"
                    " last_error, consecutive_failures, instruments_seen,"
                    " updated_at FROM exchange_health ORDER BY exchange")]
            return {"exchanges": rows}

    def reporting(self) -> Dict[str, object]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT exchange, instrument_type,"
                " json_extract(metadata_json,'$.strategy_id'),"
                " json_extract(metadata_json,'$.regime_id'),"
                " COUNT(*), COALESCE(SUM(pnl_micro_usdt),0),"
                " COALESCE(AVG((julianday(closed_at)-julianday(opened_at))*86400),0)"
                " FROM positions WHERE status='CLOSED'"
                " GROUP BY exchange, instrument_type,"
                " json_extract(metadata_json,'$.strategy_id'),"
                " json_extract(metadata_json,'$.regime_id')"
                " ORDER BY SUM(pnl_micro_usdt) DESC").fetchall()
            breakdown = [
                {"exchange": row[0], "instrument_class": row[1],
                 "strategy_id": row[2], "regime_id": row[3],
                 "trades": row[4], "net_pnl_micro_usdt": row[5],
                 "avg_holding_seconds": int(row[6] or 0)}
                for row in rows]
            funnel_values = funnel.snapshot(self.conn)
            candidates = int(funnel_values.get("candidates_constructed", 0))
            entries = int(funnel_values.get("paper_entries", 0))
            conversion = (str(Decimal(entries) / Decimal(candidates))
                          if candidates else None)
            return {"breakdown": breakdown,
                    "candidate_to_entry_conversion": conversion,
                    "funnel": funnel_values,
                    "capital_utilisation": self._telemetry_unlocked().get(
                        "caps", {})}

    def dashboard(self) -> Dict[str, object]:
        """One coherent payload for SSE pushes and first paint."""
        with self.lock:
            return {
                "snapshot": self._snapshot_unlocked(),
                "buckets": self._buckets_unlocked()["buckets"],
                "positions": self._positions_unlocked()["positions"],
                "chain": self._chain_unlocked(),
                "telemetry": self._telemetry_unlocked(),
                "trades": self._trades_unlocked()["trades"],
                "risk": self._risk_unlocked(),
                "ledger": self._ledger_unlocked(),
                "finance": self._finance_unlocked(),
                "intelligence": self._intelligence_unlocked(),
                "wallet": self.wallet(),
                "learning": learning.snapshot(self.conn),
                "exchanges": self.exchanges(),
                "reporting": self.reporting(),
            }

    def publish(self, payload: Dict[str, object]) -> None:
        try:
            self.events.put_nowait(payload)
        except queue.Full:
            pass

    def publish_dashboard(self) -> None:
        self.publish(self.dashboard())

    def set_state(self, target: str, audit_context: str = "") -> Dict[str, object]:
        with self.lock:
            previous = state.load(self.conn)
            new = state.transition(
                self.conn, state.Power(target), audit_context=audit_context)
            # POWER_ON is a transient step, never an operating mode: the
            # autotrader is always on while the application is powered. The
            # separate state is still recorded in the audit log and remains
            # reachable from PowerStation; it just does not idle there.
            if new is state.Power.POWER_ON:
                new = state.transition(
                    self.conn, state.Power.AUTOTRADER_RUNNING,
                    audit_context=audit_context + " auto_start")
            failures: List[str] = []
            if new is state.Power.POWER_OFF:
                failures = self.resources.teardown()
            self.log.info("lifecycle", "power transition", {
                "previous": previous.value,
                "current": new.value,
                "audit_context": audit_context,
                "resource_failures": failures,
            })
            result = self._snapshot_unlocked()
            result["transitioned_to"] = new.value
            result["resources_torn_down"] = (
                new is state.Power.POWER_OFF and not failures)
            result["resource_failures"] = failures
            if self.lifecycle is not None:
                try:
                    self.lifecycle(new)
                    result["lifecycle_ok"] = True
                except Exception as exc:  # state stays committed; report it
                    result["lifecycle_ok"] = False
                    result["lifecycle_error"] = type(exc).__name__
                    self.log.exception(
                        "lifecycle", "lifecycle hook failed", exc,
                        {"target": new.value})
        self.publish_dashboard()
        return result

    def register_resource(self, name: str, closer: Callable[[], None]) -> None:
        self.resources.register(name, closer)


def _handler_for(ctx: Context, index_html: bytes):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Sandwich/0.1"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        _headers_sent = False

        def log_message(self, fmt, *args):
            return  # keep the console quiet; logs belong in SQLite

        def _json(self, status: int, payload: Dict[str, object]) -> None:
            if int(status) >= 500:
                ctx.log.warning("web", "request failed", {
                    "status": int(status), "path": self.path,
                    "payload": payload,
                })
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self._headers_sent = True
            self.wfile.write(body)

        def _body(self) -> Dict[str, object]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("invalid body length")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("body must be an object")
            return data

        def _static(self, path: str) -> bool:
            asset = STATIC_ASSETS.get(path)
            if asset is None:
                return False
            filename, content_type = asset
            target = pathlib.Path(ctx.settings.static_dir) / filename
            if not target.exists():
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return True
            body = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self._headers_sent = True
            self.wfile.write(body)
            return True

        def _sse(self, event: str, payload: Dict[str, object]) -> None:
            body = ("event: {0}\ndata: {1}\n\n".format(
                event, json.dumps(payload, default=str))).encode("utf-8")
            self.wfile.write(body)
            self.wfile.flush()

        def _telemetry(self) -> None:
            is_off = ctx.current_power() is state.Power.POWER_OFF
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self._headers_sent = True
            try:
                self._sse("dashboard", ctx.dashboard())
                while not is_off:
                    try:
                        event = ctx.events.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        is_off = ctx.current_power() is state.Power.POWER_OFF
                        continue
                    self._sse("dashboard", event)
                    is_off = ctx.current_power() is state.Power.POWER_OFF
                self._sse("close", {"reason": "POWER_OFF"})
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.close_connection = True

        def do_GET(self):  # noqa: N802
            self._headers_sent = False
            try:
                self._dispatch_get()
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                ctx.log.exception(
                    "web", "unhandled GET request failure", exc,
                    {"path": self.path})
                if not self._headers_sent:
                    try:
                        self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                   {"error": "internal_error"})
                    except Exception:
                        pass

        def _dispatch_get(self) -> None:
            path = self.path.split("?", 1)[0]
            if self._static(path):
                return
            if path == "/api/telemetry":
                self._telemetry()
                return
            if path == "/api/telemetry/status":
                self._json(HTTPStatus.OK, ctx.telemetry())
                return
            if path == "/api/dashboard":
                self._json(HTTPStatus.OK, ctx.dashboard())
                return
            if path == "/api/buckets":
                self._json(HTTPStatus.OK, ctx.buckets())
                return
            if path == "/api/positions":
                self._json(HTTPStatus.OK, ctx.positions())
                return
            if path == "/api/chain":
                self._json(HTTPStatus.OK, ctx.chain())
                return
            if path == "/api/trades":
                self._json(HTTPStatus.OK, ctx.trades())
                return
            if path == "/api/risk":
                self._json(HTTPStatus.OK, ctx.risk())
                return
            if path == "/api/logs":
                params = urllib.parse.parse_qs(
                    urllib.parse.urlsplit(self.path).query)
                try:
                    limit = int(params.get("limit", ["200"])[0])
                except (TypeError, ValueError):
                    limit = 200
                try:
                    since_id = int(params["since_id"][0]) \
                        if params.get("since_id") else None
                except (TypeError, ValueError):
                    since_id = None
                self._json(HTTPStatus.OK, ctx.logs(
                    level=params.get("level", [None])[0],
                    subsystem=params.get("subsystem", [None])[0],
                    contains=params.get("contains", [None])[0],
                    limit=limit, since_id=since_id))
                return
            if path == "/api/ledger":
                self._json(HTTPStatus.OK, ctx.ledger())
                return
            if path == "/api/finance":
                self._json(HTTPStatus.OK, ctx.finance())
                return
            if path == "/api/intelligence":
                self._json(HTTPStatus.OK, ctx.intelligence())
                return
            if path == "/api/wallet":
                self._json(HTTPStatus.OK, ctx.wallet())
                return
            if path == "/api/learning":
                self._json(HTTPStatus.OK, ctx.learning())
                return
            if path == "/api/opportunities":
                self._json(HTTPStatus.OK, ctx.opportunities())
                return
            if path == "/api/exchanges":
                self._json(HTTPStatus.OK, ctx.exchanges())
                return
            if path == "/api/reporting":
                self._json(HTTPStatus.OK, ctx.reporting())
                return
            if path in ("/", "/index.html"):
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(index_html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'self'; "
                    "script-src 'self'; img-src 'self' data:; "
                    "connect-src 'self'")
                self.end_headers()
                self._headers_sent = True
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
                    "lifecycle_ok": snap.get("lifecycle_ok", True),
                })
            except state.TransitionError as exc:
                current = state.load(ctx.conn)
                active = db.active_positions(ctx.conn)
                ctx.log.warning("power", "power transition refused", {
                    "previous": previous.value,
                    "requested": target.value,
                    "error": str(exc),
                    "active_positions": int(active),
                    "audit_context": "source=POWERSTATION",
                })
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
            self._headers_sent = False
            try:
                self._dispatch_post()
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                ctx.log.exception(
                    "web", "unhandled POST request failure", exc,
                    {"path": self.path})
                if not self._headers_sent:
                    try:
                        self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                   {"error": "internal_error"})
                    except Exception:
                        pass

        def _dispatch_post(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/api/power/state":
                self._power_state(ctx)
                return
            if path != "/api/state":
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            host = self.client_address[0] if self.client_address else ""
            origin = self.headers.get("Origin", "")
            if not is_loopback_address(host) or (origin and not is_loopback_origin(origin)):
                self._json(HTTPStatus.FORBIDDEN, {
                    "error": "forbidden", "detail": "loopback same-origin only"})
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
    template_path = pathlib.Path(settings.static_dir).parent / "templates" / "index.html"
    index_path = template_path if template_path.exists() else (
        pathlib.Path(settings.static_dir) / "index.html")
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
