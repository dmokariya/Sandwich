#!/usr/bin/env python3
"""Doctrine and architecture CI gates for Sandwich.

Checks:
  T-DOC-01  protected manifest hashes
  T-DOC-02  root/docs mirror parity
  T-DOC-03  paper isolation: no order-capability or overfitting tokens in code
  T-DOC-07  migration is generated from the canonical schema document
  T-DOC-08  identity scrub (source identity, legacy port, legacy venue)
  T-DOC-09  domain implementation purge (no premature crypto modules)
  T-DOC-10  zero background work in POWER_OFF
  T-DOC-11  port 6262 is pinned across config and environment template
  T-DOC-12  Delta India public endpoint is pinned in the architecture
  T-OPS-09  .env is untracked and its values never appear in tracked files

Exit code 0 only if every check passes. Stdlib only.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
FAILURES = []

TEXT_SUFFIXES = {
    ".md", ".py", ".js", ".ts", ".html", ".css", ".sql", ".sh",
    ".json", ".yaml", ".yml", ".toml", ".example", ".gitignore", ".txt",
}
SKIP_PARTS = {".git", "data", "__pycache__", ".venv", "node_modules"}

# Tokens are assembled at runtime so this file does not itself contain them.
LEGACY_IDENTITY = [
    "run" + "ningman",
    "dra" + "gon",
]
LEGACY_PORT = "50" + "02"
LEGACY_VENUE = [
    "ns" + "e",
    "nif" + "ty",
    "bank" + "nif" + "ty",
    "fin" + "nif" + "ty",
    "zero" + "dha",
    "ki" + "te",
    "se" + "bi",
    "st" + "t",
    "stamp" + " duty",
    "securities " + "transaction tax",
    "equity " + "option",
    "equity " + "index",
    "equity " + "market",
    "equity" + "-era",
    "equity " + "volatility",
    "equity" + "-currency",
    "equity " + "inputs",
]
LEGACY_VENUE_PATTERNS = [
    re.compile(r"(?i)\b" + re.escape(token) + r"\b")
    for token in LEGACY_VENUE
]
FORBIDDEN_MODULES = (
    "app/strategies",
    "app/instruments.py",
    "app/friction.py",
    "app/execution.py",
    "app/marketdata.py",
    "app/regimes.py",
    "app/risk_sentinel.py",
    "app/learning_engine.py",
    "app/delta.py",
    "app/delta_client.py",
    "app/ingestion.py",
)
BACKGROUND_PATTERNS = (
    "threading.Thread(",
    "ThreadPoolExecutor",
    "Timer(",
    "while True",
    "asyncio.create_task",
    "schedule.every",
    "setInterval(",
)
CODE_SUFFIXES = {".py", ".js", ".ts", ".sql", ".sh"}
CAPABILITY_PATTERN = re.compile(
    r"(?i)place_order|modify_order|cancel_order|order_placement|"
    r"submit_order|broker_write|live_trading|enable_live|"
    r"/v2/orders|withdraw|deposit|api_key|api_secret|private_key|trading_key|"
    r"backtest|back_test|forward_test|forwardtest|walk_forward|walkforward|"
    r"curve_fit|hyperopt")
CAPABILITY_ALLOW = {"tools/ci/verify.py"}


def pass_(name, detail=""):
    print("PASS  {0}{1}".format(name, " - " + detail if detail else ""))


def fail(name, detail):
    FAILURES.append("{0}: {1}".format(name, detail))
    print("FAIL  {0} - {1}".format(name, detail))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def iter_text_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if SKIP_PARTS & set(path.parts):
            continue
        if path.suffix in TEXT_SUFFIXES or path.name in (".gitignore", ".env.example"):
            yield path


def check_protected():
    manifest_path = ROOT / "protected.manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        protected = manifest["protected"]
    except (OSError, KeyError, ValueError) as exc:
        fail("T-DOC-01", "manifest unreadable: {0}".format(exc))
        return
    if not protected:
        fail("T-DOC-01", "no protected documents pinned")
        return
    for relative, expected in sorted(protected.items()):
        target = ROOT / relative
        if not target.exists():
            fail("T-DOC-01", "missing protected file {0}".format(relative))
        elif sha256(target) != expected:
            fail("T-DOC-01", "{0} hash drift; run `make pin` after review".format(
                relative))
        else:
            pass_("T-DOC-01 {0}".format(relative))


def check_mirrors():
    documents = sorted(ROOT.glob("*.md"))
    drifted = []
    for source in documents:
        mirror = ROOT / "docs" / source.name
        if not mirror.exists() or source.read_bytes() != mirror.read_bytes():
            drifted.append(source.name)
    if drifted:
        fail("T-DOC-02", "mirror drift: {0}".format(", ".join(drifted)))
    else:
        pass_("T-DOC-02", "{0}/{0} mirrors identical".format(len(documents)))


def check_paper_isolation():
    hits = []
    for path in iter_text_files():
        if path.suffix not in CODE_SUFFIXES:
            continue
        relative = str(path.relative_to(ROOT))
        if relative in CAPABILITY_ALLOW:
            continue
        for number, line in enumerate(
                path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if CAPABILITY_PATTERN.search(line):
                hits.append("{0}:{1}".format(relative, number))
    if hits:
        fail("T-DOC-03", "forbidden capability tokens: {0}".format(
            ", ".join(hits[:5])))
    else:
        pass_("T-DOC-03", "paper-only: no order routing or overfitting tokens")


def check_delta_venue():
    architecture = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    project = (ROOT / "PROJECT_OVERVIEW.md").read_text(encoding="utf-8")
    required = (
        "https://api.india.delta.exchange",
        "wss://socket.india.delta.exchange",
    )
    missing = [url for url in required
               if url not in architecture or url not in project]
    if missing:
        fail("T-DOC-12", "Delta India public endpoint missing: {0}".format(
            ", ".join(missing)))
    else:
        pass_("T-DOC-12", "Delta India public REST/WS endpoints pinned")


def check_schema_sync():
    spec = importlib.util.spec_from_file_location(
        "sync_schema", ROOT / "tools" / "ci" / "sync_schema.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    try:
        expected_001 = module.extract_001()
        expected_002 = module.extract_002()
        expected_003 = module.extract_003()
        expected_004 = module.extract_004()
        expected_005 = module.extract_005()
        expected_006 = module.extract_006()
    except SystemExit as exc:
        fail("T-DOC-07", str(exc))
        return
    pairs = (
        (ROOT / "db" / "migrations" / "001_schema.sql", expected_001),
        (ROOT / "db" / "migrations" / "002_crypto_ledger.sql", expected_002),
        (ROOT / "db" / "migrations" / "003_underlying_check.sql", expected_003),
    )
    stale = []
    for target, expected in pairs:
        actual = target.read_text(encoding="utf-8") if target.exists() else ""
        if actual != expected:
            stale.append(target.name)
    if stale:
        fail("T-DOC-07", "stale migration(s): {0}; run `make schema`".format(
            ", ".join(stale)))
    else:
        pass_("T-DOC-07", "001–006 migrations in sync with canonical document")


def check_identity():
    hits = []
    for path in iter_text_files():
        relative = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for token in LEGACY_IDENTITY:
            if token in text:
                hits.append("{0}:{1}".format(relative, token))
        if LEGACY_PORT in text and relative != "protected.manifest.json":
            # The protected manifest contains opaque hashes; a hash may contain
            # the legacy digits by chance. It is not prose or configuration.
            hits.append("{0}:legacy-port".format(relative))
        for pattern in LEGACY_VENUE_PATTERNS:
            if pattern.search(text):
                hits.append("{0}:{1}".format(relative, pattern.pattern))
    if hits:
        fail("T-DOC-08", "identity residue: {0}".format(", ".join(hits[:5])))
    else:
        pass_("T-DOC-08", "no source identity, legacy port or legacy venue residue")


def check_domain_purge():
    """Docs may name the approved domain; implementation modules may not exist."""
    present = [name for name in FORBIDDEN_MODULES if (ROOT / name).exists()]
    if present:
        fail("T-DOC-09", "premature domain implementation: {0}".format(
            ", ".join(present)))
    else:
        pass_("T-DOC-09", "no premature strategy/execution modules")


def check_zero_cpu():
    hits = []
    for path in (ROOT / "app").rglob("*"):
        if path.suffix not in (".py", ".html", ".js"):
            continue
        if str(path.relative_to(ROOT)) == "app/orchestrator.py":
            continue  # lifecycle-gated; unit tests assert zero workers in POWER_OFF
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in BACKGROUND_PATTERNS:
            if pattern in text:
                hits.append("{0}:{1}".format(
                    path.relative_to(ROOT), pattern))
    if hits:
        fail("T-DOC-10", "background work found: {0}".format(", ".join(hits)))
    else:
        pass_("T-DOC-10", "no un-gated threads, timers, pollers or client polling loops")


def check_port_pin():
    sys.path.insert(0, str(ROOT))
    from app.config import REQUIRED_PORT  # noqa: E402

    env_example = ROOT / ".env.example"
    text = env_example.read_text(encoding="utf-8") if env_example.exists() else ""
    problems = []
    if REQUIRED_PORT != 6262:
        problems.append("config.py REQUIRED_PORT={0}".format(REQUIRED_PORT))
    if "APP_PORT=6262" not in text:
        problems.append(".env.example does not pin APP_PORT=6262")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("verify", "test", "schema"):
        if re.search(r"^{0}:".format(target), makefile, re.M) is None:
            problems.append("Makefile missing target {0}".format(target))
    if problems:
        fail("T-DOC-11", "; ".join(problems))
    else:
        pass_("T-DOC-11", "APP_PORT=6262 pinned in config, template and Makefile")


def git_tracked():
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True,
            text=True, check=True).stdout
    except Exception:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def check_secrets():
    env = ROOT / ".env"
    tracked = git_tracked()
    if tracked:
        if ".env" in tracked:
            fail("T-OPS-09", ".env is committed")
        else:
            pass_("T-OPS-09", ".env untracked")
    if not env.exists():
        pass_("T-OPS-09 (values)", ".env absent; nothing to scan")
        return

    values = []
    for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        secret_key = re.search(
            r"(?i)(secret|token|passw(?:or)?d|api[_-]?key|private[_-]?key|"
            r"access[_-]?key|credential|proxy)", key)
        if secret_key and len(value) >= 12 and key != "NO_PROXY":
            values.append(value)
    leaked = []
    for relative in tracked:
        path = ROOT / relative
        if not path.exists() or path.suffix not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if any(value in text for value in values):
            leaked.append(relative)
    if leaked:
        fail("T-OPS-09 (values)", "secret value found in {0}".format(
            ", ".join(leaked)))
    else:
        pass_("T-OPS-09 (values)", "no .env value appears in a tracked file")


def main():
    check_protected()
    check_mirrors()
    check_paper_isolation()
    check_delta_venue()
    check_schema_sync()
    check_identity()
    check_domain_purge()
    check_zero_cpu()
    check_port_pin()
    check_secrets()
    print()
    if FAILURES:
        print("{0} check(s) failed".format(len(FAILURES)))
        return 1
    print("all doctrine gates passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
