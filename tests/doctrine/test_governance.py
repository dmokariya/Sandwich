"""Doctrine checks that must hold for every commit."""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import unittest

from app import config, integrity

ROOT = pathlib.Path(__file__).resolve().parents[2]

LEGACY_IDENTITY = ["run" + "ningman", "dra" + "gon"]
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
BACKGROUND_PATTERNS = (
    "threading.Thread(",
    "ThreadPoolExecutor",
    "Timer(",
    "while True",
    "asyncio.create_task",
    "schedule.every",
    "setInterval(",
)


class GateTests(unittest.TestCase):
    def test_every_doctrine_gate_passes(self) -> None:
        result = subprocess.run(
            ["python3", "tools/ci/verify.py"], cwd=str(ROOT),
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0,
                         result.stdout + result.stderr)

    def test_manifest_detects_hash_drift(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as raw:
            root = pathlib.Path(raw)
            target = root / "frozen.md"
            target.write_text("amended\n", encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "protected": {"frozen.md": hashlib.sha256(
                    b"original\n").hexdigest()}}), encoding="utf-8")
            report = integrity.check(manifest, root)
        self.assertFalse(report.ok)
        self.assertIn("hash:frozen.md", report.failures)

    def test_manifest_accepts_matching_hash(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as raw:
            root = pathlib.Path(raw)
            target = root / "frozen.md"
            target.write_text("frozen\n", encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "protected": {"frozen.md": hashlib.sha256(
                    target.read_bytes()).hexdigest()}}), encoding="utf-8")
            report = integrity.check(manifest, root)
        self.assertTrue(report.ok)

    def test_protected_manifest_is_pinned(self) -> None:
        manifest = json.loads(
            (ROOT / "protected.manifest.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(manifest["protected"]), 3)
        report = integrity.check(ROOT / "protected.manifest.json", ROOT)
        self.assertTrue(report.ok, report.failures)


class MirrorTests(unittest.TestCase):
    def test_root_documents_match_docs_byte_for_byte(self) -> None:
        documents = sorted(ROOT.glob("*.md"))
        self.assertTrue(documents)
        for source in documents:
            mirror = ROOT / "docs" / source.name
            self.assertTrue(mirror.exists(), source.name)
            self.assertEqual(source.read_bytes(), mirror.read_bytes(), source.name)


class SchemaSourceTests(unittest.TestCase):
    def test_migration_is_generated_from_the_canonical_document(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "sync_schema", ROOT / "tools" / "ci" / "sync_schema.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        expected_001 = module.extract_001()
        expected_002 = module.extract_002()
        expected_003 = module.extract_003()
        expected_004 = module.extract_004()
        expected_005 = module.extract_005()
        expected_006 = module.extract_006()
        self.assertEqual(
            expected_001,
            (ROOT / "db" / "migrations" / "001_schema.sql").read_text(
                encoding="utf-8"))
        self.assertEqual(
            expected_002,
            (ROOT / "db" / "migrations" / "002_crypto_ledger.sql").read_text(
                encoding="utf-8"))
        self.assertEqual(
            expected_003,
            (ROOT / "db" / "migrations" / "003_underlying_check.sql").read_text(
                encoding="utf-8"))
        self.assertEqual(
            expected_004,
            (ROOT / "db" / "migrations" / "004_engine_expansion.sql").read_text(
                encoding="utf-8"))
        self.assertEqual(
            expected_005,
            (ROOT / "db" / "migrations" / "005_multi_asset_check.sql").read_text(
                encoding="utf-8"))
        self.assertEqual(
            expected_006,
            (ROOT / "db" / "migrations" / "006_quote_currency.sql").read_text(
                encoding="utf-8"))

    def test_schema_document_owns_the_only_ddl_block(self) -> None:
        matches = [
            path for path in ROOT.rglob("*.md")
            if "CREATE TABLE IF NOT EXISTS" in path.read_text(
                encoding="utf-8", errors="ignore")
        ]
        self.assertTrue(matches)
        self.assertEqual({path.name for path in matches}, {"DATABASE_SCHEMA.md"})


class IdentityTests(unittest.TestCase):
    def text_files(self):
        suffixes = {".md", ".py", ".html", ".sql", ".json", ".sh",
                    ".yaml", ".yml", ".example"}
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            if path.suffix in suffixes or path.name == ".env.example":
                yield path

    def test_no_legacy_identity_residue(self) -> None:
        hits = []
        for path in self.text_files():
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            for token in LEGACY_IDENTITY:
                if token in text:
                    hits.append(str(path.relative_to(ROOT)))
            if (LEGACY_PORT in text
                    and path.name != "protected.manifest.json"):
                hits.append(str(path.relative_to(ROOT)) + ":legacy-port")
            for pattern in LEGACY_VENUE_PATTERNS:
                if pattern.search(text):
                    hits.append(
                        str(path.relative_to(ROOT)) + ":" + pattern.pattern)
        self.assertEqual(hits, [])

    def test_delta_public_endpoints_are_pinned(self) -> None:
        architecture = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
        project = (ROOT / "PROJECT_OVERVIEW.md").read_text(encoding="utf-8")
        for url in ("https://api.india.delta.exchange",
                    "wss://socket.india.delta.exchange"):
            self.assertIn(url, architecture)
            self.assertIn(url, project)

    def test_no_domain_modules_were_carried_over(self) -> None:
        forbidden = [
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
        ]
        present = [name for name in forbidden if (ROOT / name).exists()]
        self.assertEqual(present, [])

    def test_port_is_pinned_to_6262(self) -> None:
        self.assertEqual(config.REQUIRED_PORT, 6262)
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("APP_PORT=6262", text)


class ZeroCpuTests(unittest.TestCase):
    def test_app_package_starts_no_background_work(self) -> None:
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
        self.assertEqual(hits, [])

    def test_workers_allowed_only_while_autotrader_running(self) -> None:
        from app.state import Power, background_workers_allowed
        for power in Power:
            self.assertEqual(
                background_workers_allowed(power),
                power is Power.AUTOTRADER_RUNNING)


if __name__ == "__main__":
    unittest.main()
