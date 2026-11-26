"""Boot sequence and process entrypoint for Sandwich.

Order is deliberate and fail-closed:

1. load settings (port must be 6262, host must be loopback);
2. verify protected document hashes;
3. initialise SQLite (WAL + FULL) and record the verdict;
4. bind 127.0.0.1:6262 before the warm-up, then power on and serve.

Any failure stops the process. There is no fallback port and no degraded mode.
"""
from __future__ import annotations

import signal
import sqlite3
import sys
from decimal import Decimal

from app import db, integrity, logbook, state, web
from app.adapters.binance_client import BinancePublicClient
from app.adapters.delta_client import DeltaPublicClient
from app.config import ConfigError, Settings, load_settings
from app.domain import sentinel, universe, venues, wallet
from app.engine import bootstrap, matcher
from app.orchestrator import Orchestrator

MARKET_SYMBOLS = (
    tuple(universe.PERPETUAL_SYMBOLS.values())
    + venues.DELTA_SPOT_WATCHLIST
    + venues.BINANCE_SPOT_WATCHLIST
    + venues.BINANCE_FUTURES_WATCHLIST)
PRIMARY_SYMBOL = universe.PERPETUAL_SYMBOLS["BTC"]


def start_autotrader(conn: sqlite3.Connection) -> state.Power:
    """Bring a booted application to AUTOTRADER_RUNNING.

    POWER_ON is a transient step, not an operating mode. The four states and
    the POWER_OFF guard are unchanged; the app simply does not idle in ON.
    ``TAKE_BREAK`` is an owner decision: a restart must not resume trading
    behind the owner's back, so the break survives boot unchanged.
    """
    current = state.load(conn)
    if current is state.Power.TAKE_BREAK:
        return current
    if current is state.Power.POWER_OFF:
        current = state.transition(
            conn, state.Power.POWER_ON,
            audit_context="source=BOOT auto_start")
    if current is state.Power.POWER_ON:
        current = state.transition(
            conn, state.Power.AUTOTRADER_RUNNING,
            audit_context="source=BOOT auto_start")
    return current


def create_app(settings: Settings = None,
               auto_start: bool = True,
               start_lifecycle: bool = True) -> web.Context:
    """Build the process context.

    ``start_lifecycle=False`` leaves the orchestrator idle so ``serve`` can
    bind the loopback port before the seven-day warm-up runs. The production
    entrypoint always defers it; tests keep the one-call default.
    """
    settings = settings or load_settings()

    report = integrity.check(settings.manifest_path,
                             settings.manifest_path.parent)
    conn = db.initialise(settings.db_path)
    integrity.record(conn, report)

    if not report.ok:
        conn.close()
        raise db.BootError(
            "protected document integrity failed: {0}".format(
                ", ".join(report.failures)))

    state.reconcile(conn)
    state.mark_shutdown(conn, clean=False)
    # Seed the paper account at initialisation so the 10,000 USDT balance is
    # present before any worker or candidate exists. The seed is idempotent.
    bootstrap.ensure_account(conn)
    wallet.ensure_wallets(conn)
    if auto_start:
        wallet.ensure_inr_allocation(conn, venues.DELTA)
        wallet.sync_account_mirror(
            conn, bootstrap.usdt_inr_reference_rate_paise(conn))

    ctx = web.Context(conn, settings, report.as_dict())
    clients = {
        venues.DELTA: DeltaPublicClient(timeout=6.0),
        venues.BINANCE_SPOT: BinancePublicClient(venues.BINANCE_SPOT, timeout=10.0),
        venues.BINANCE_FUTURES: BinancePublicClient(
            venues.BINANCE_FUTURES, timeout=10.0),
    }
    orchestrator = Orchestrator(
        conn, MARKET_SYMBOLS,
        # Operational risk floor after the 2026-11-25 loss review: one parent
        # per underlying and a 0.25% daily loss stop. The Sentinel's documented
        # maximum envelope (5% / 10% / 8 concurrent) remains unchanged.
        sentinel.SentinelConfig(
            max_positions_per_underlying=1,
            max_daily_loss_pct=Decimal("0.0025")),
        matcher.MatcherConfig(allow_partial=True),
        db_lock=ctx.lock, clients=clients,
        primary_symbol=PRIMARY_SYMBOL, on_update=ctx.publish_dashboard)
    ctx.attach_market(orchestrator)
    ctx.attach_lifecycle(orchestrator.sync_state)
    if start_lifecycle:
        activate_lifecycle(ctx, orchestrator, conn, auto_start=auto_start)
        report_boot(ctx)
    return ctx


def activate_lifecycle(ctx: web.Context, orchestrator: Orchestrator,
                       conn: sqlite3.Connection,
                       auto_start: bool = True) -> None:
    """Power on and start the workers, or sync an idle lifecycle.

    Deliberately separate from ``create_app``: the port is bound first, so a
    supervisor never mistakes the seven-day warm-up for a dead process.
    """
    current = state.load(conn)
    if auto_start:
        # A launched application is a trading application: power on and start
        # the autotrader. POWER_OFF remains the explicit, externally controlled
        # idle state and is still refused while positions are open.
        try:
            current = start_autotrader(conn)
            orchestrator.sync_state(current)
            return
        except Exception as exc:
            ctx.log.exception(
                "boot", "auto-start lifecycle failed", exc,
                {"action": "forced POWER_OFF"})
            _force_power_off(ctx, conn)
            return
    if current is not state.Power.POWER_OFF:
        try:
            orchestrator.sync_state(current)
        except Exception as exc:
            ctx.log.exception(
                "boot", "lifecycle sync failed", exc,
                {"action": "forced POWER_OFF"})
            _force_power_off(ctx, conn)


def _force_power_off(ctx: web.Context, conn: sqlite3.Connection) -> None:
    try:
        state.transition(conn, state.Power.POWER_OFF,
                         audit_context="source=BOOT lifecycle_failure")
    except Exception as inner:
        ctx.log.exception(
            "boot", "POWER_OFF recovery after boot failure failed", inner)


def report_boot(ctx: web.Context) -> None:
    """Log and print the boot summary once the lifecycle is actually up."""
    snap = ctx.snapshot()
    integrity = snap["integrity"]
    ctx.log.info("boot", "Sandwich booted", {
        "db": str(ctx.settings.db_path),
        "port": ctx.settings.port,
        "state": snap["state"]["app_power_state"],
        "integrity": integrity["ok"],
        "counts": snap["counts"],
    })
    print("Sandwich boot: db={0}".format(ctx.settings.db_path))
    print("  integrity: {0} ({1} documents)".format(
        "PASS" if integrity["ok"] else "FAIL", integrity["checked"]))
    print("  state: {0}".format(snap["state"]["app_power_state"]))
    print("  counts: {0}".format(snap["counts"]))


def serve(ctx: web.Context, activate=None) -> None:
    """Bind 127.0.0.1:6262 before any slow boot work, then serve.

    Supervisors (PowerStation, launchd) use an open port as the liveness
    signal. Binding here keeps the 28-60s warm-up inside their wait window
    instead of reporting the app as off and spawning a duplicate.
    """
    server = web.build_server(ctx.settings, ctx)
    print("  listening: http://{0}:{1}".format(
        ctx.settings.host, ctx.settings.port))
    if activate is not None:
        try:
            activate()
        except BaseException:
            server.server_close()
            raise

    def shutdown(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()
        if ctx.market is not None:
            try:
                ctx.market.stop()
            except Exception as exc:
                ctx.log.exception("lifecycle", "market stop failed", exc)
        ctx.resources.teardown()
        state.mark_shutdown(ctx.conn, clean=True)
        ctx.log.info("lifecycle", "Sandwich stopped")
        ctx.conn.close()


def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    try:
        settings = load_settings()
    except ConfigError as exc:
        print("Sandwich refused to start: {0}".format(exc), file=sys.stderr)
        return 2

    logbook.configure(settings.environment.get("LOG_PATH"),
                      settings.redactor)

    # Refuse before opening the database, starting workers or hydrating
    # candles. A second launch must be a cheap no-op, not a CPU and REST
    # storm that races the live server.
    busy = web.port_is_busy(settings)
    if busy is not None:
        logbook.log_exception(
            "boot", "port {0} unavailable: already in use".format(
                settings.port))
        print("Sandwich refused to start: port {0} is busy; Sandwich refuses"
              " to fall back to another port".format(settings.port),
              file=sys.stderr)
        return 3

    try:
        ctx = create_app(settings, start_lifecycle=False)
    except (db.BootError, ConfigError) as exc:
        logbook.log_exception("boot", "Sandwich refused to start", exc)
        print("Sandwich refused to start: {0}".format(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        logbook.log_exception("boot", "unexpected boot failure", exc)
        print("Sandwich refused to start: {0}".format(exc), file=sys.stderr)
        return 1

    def activate() -> None:
        activate_lifecycle(ctx, ctx.market, ctx.conn, auto_start=True)
        report_boot(ctx)

    try:
        serve(ctx, activate=activate)
    except web.PortInUseError as exc:
        logbook.log_exception("boot", "port 6262 unavailable", exc)
        print("Sandwich refused to start: {0}".format(exc), file=sys.stderr)
        try:
            state.mark_shutdown(ctx.conn, clean=True)
        finally:
            ctx.conn.close()
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
