"""Converter framework: AKN round-trip, licence refusal, a stable manifest, polite
fetching, offline convert, and a pack built from AKN only. No network."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.ingest import registry
from citebot.ingest.akn import AKN, read_akn, write_akn
from citebot.ingest.base import Converter, Fetcher, NetworkBlocked, no_network, user_agent
from citebot.ingest.run import ingest, load_all, manifest
from citebot.ingest.sample import SampleConverter
from citebot.model import Expression, Provision, Work, eid, expr_uri, work_uri
from citebot.pack import build_from

ROOT = Path(__file__).resolve().parents[1]


def _full_record():
    """Every model field set to something other than its default."""
    uri = work_uri("ch", "2018-06-15", "954.1")
    work = Work(uri, "ch", "act", "954.1", "FinIA/FINIG", "Bundesgesetz über die Finanzinstitute & Co <test>",
                ("de", "fr", "it"))
    expression = Expression(
        expr_uri=expr_uri(uri, "en", "2026-10-01"), work_uri=uri, language="en", version_date="2026-10-01",
        authoritative=False, translation="unofficial", in_force_from="2026-10-01", in_force_to="2030-12-31",
        consolidated=True, source_url="https://example.invalid/a?b=1&c=2", source_format="html",
        licence_id="fedlex-publv", fetched_at="2026-11-24T10:00:00Z", content_hash="abc123",
        note="Unofficial translation — not binding. Quotes \"here\".", eli="https://example.invalid/eli",
    )
    provisions = [
        Provision(expression.expr_uri, eid("1"), "Art. 1", "Purpose", "Line one.\n  Indented line two & <three>.",
                  sort_key="000001", as_of="1. Oktober 2026"),
        Provision(expression.expr_uri, eid("2"), "Art. 2", "", "", sort_key="000002", as_of=""),
        Provision(expression.expr_uri, eid("2", "art", ("para", "1")), "1", "Sub", "Paragraph text ü ß é.",
                  parent_eid="art_2", sort_key="000002/1", as_of="2026-10-01"),
        # A child whose parent is not in the file still keeps its parent eId.
        Provision(expression.expr_uri, eid("9", "art", ("para", "3")), "3", "Orphan", "Orphan text.",
                  parent_eid="art_9", sort_key="000009/3"),
        Provision(expression.expr_uri, eid("21", "sec"), "section 21", "A section", "Section text.",
                  sort_key="000021"),
        Provision(expression.expr_uri, eid("5", "reg"), "reg 5", "A regulation", "Reg text.", sort_key="000005"),
    ]
    return work, expression, provisions


class AknTest(unittest.TestCase):
    def test_round_trip_is_lossless_for_every_model_field(self) -> None:
        work, expression, provisions = _full_record()
        with TemporaryDirectory() as tmp:
            path = write_akn(work, expression, provisions, Path(tmp) / "x.xml")
            self.assertEqual(read_akn(path), (work, expression, provisions))

    def test_the_file_is_akn_3_with_frbr_identity_and_eids(self) -> None:
        work, expression, provisions = _full_record()
        with TemporaryDirectory() as tmp:
            path = write_akn(work, expression, provisions, Path(tmp) / "x.xml")
            text = path.read_text(encoding="utf-8")
        self.assertIn(f'xmlns="{AKN}"', text)
        for tag in ("FRBRWork", "FRBRExpression", "FRBRManifestation", "proprietary", "<body"):
            self.assertIn(tag, text)
        self.assertIn('<article eId="art_1"', text)
        self.assertIn('<paragraph eId="art_2__para_1"', text)
        self.assertIn('<section eId="sec_21"', text)
        self.assertIn(f'<FRBRuri value="{work.work_uri}"', text)

    def test_sample_converter_output_round_trips(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = SampleConverter().fetch(Path(tmp) / "raw")
            (work, expression, provisions), = SampleConverter().convert(paths)
            path = write_akn(work, expression, provisions, Path(tmp) / "s.xml")
            self.assertEqual(read_akn(path), (work, expression, provisions))
        self.assertEqual([p.eid for p in provisions], ["art_1", "art_2"])
        self.assertIn("not law", provisions[0].text.lower())


class LicenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        registry.CONVERTERS.pop("unlicensed", None)
        self.tmp.cleanup()

    def _licences(self, rows: list[dict]) -> Path:
        path = self.root / "licences.json"
        path.write_text(json.dumps({"licences": rows}), encoding="utf-8")
        return path

    def _row(self, licence_id: str, checked: str) -> dict:
        return {"id": licence_id, "name": "n", "url": "u", "attribution": "a", "commercial_ok": 1,
                "raw_resale_ok": 1, "notice": "x", "terms_url": "t", "terms_checked_on": checked}

    def test_missing_licence_is_refused(self) -> None:
        with mock.patch.object(registry, "LICENCES_PATH", self._licences([self._row("other", "2026-11-24")])):
            with self.assertRaisesRegex(registry.LicenceError, "not in licences.json"):
                ingest("sample", raw_root=self.root / "raw", akn_root=self.root / "akn")
        self.assertFalse((self.root / "akn").exists())

    def test_unchecked_terms_are_refused(self) -> None:
        with mock.patch.object(registry, "LICENCES_PATH", self._licences([self._row("sample-test", "")])):
            with self.assertRaisesRegex(registry.LicenceError, "no terms_checked_on"):
                ingest("sample", raw_root=self.root / "raw", akn_root=self.root / "akn")

    def test_cli_exits_non_zero_on_refusal(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        code = (
            "import sys, json, pathlib\n"
            "from unittest import mock\n"
            "from citebot.ingest import registry\n"
            f"p = pathlib.Path(r'{self._licences([self._row('sample-test', '')])}')\n"
            "with mock.patch.object(registry, 'LICENCES_PATH', p):\n"
            "    sys.argv = ['citebot', 'ingest', 'sample', '--raw', r'%s', '--akn', r'%s']\n"
            "    from citebot.__main__ import main\n"
            "    main()\n"
        ) % (self.root / "raw", self.root / "akn")
        run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("Refused", run.stderr)

    def test_real_licences_are_checked_and_fedlex_forbids_raw_resale(self) -> None:
        licences = registry.load_licences()
        for licence_id in ("eurlex-2011-833", "fedlex-publv", "sample-test"):
            self.assertTrue(registry.check_licence(licence_id, licences)["terms_url"])
        self.assertEqual(licences["fedlex-publv"]["raw_resale_ok"], 0)
        self.assertEqual(licences["eurlex-2011-833"]["commercial_ok"], 1)
        self.assertTrue(registry.is_test_licence("sample-test", licences))


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw, self.akn = self.root / "raw", self.root / "akn"

    def tearDown(self) -> None:
        registry.CONVERTERS.pop("leaky", None)
        self.tmp.cleanup()

    def test_manifest_hash_is_stable_across_two_runs(self) -> None:
        ingest("sample", fetch=True, raw_root=self.raw, akn_root=self.akn)
        first = (self.akn / "manifest.jsonl").read_bytes()
        raw_file = next(self.raw.rglob("*.txt"))
        raw_mtime = raw_file.stat().st_mtime_ns
        ingest("sample", fetch=True, raw_root=self.raw, akn_root=self.akn)
        second = (self.akn / "manifest.jsonl").read_bytes()
        self.assertEqual(hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest())
        self.assertEqual(raw_file.stat().st_mtime_ns, raw_mtime, "an unchanged raw file was rewritten")
        entry, = manifest(self.akn)
        self.assertEqual(set(entry), {"expr_uri", "path", "content_hash", "licence_id", "fetched_at"})
        self.assertEqual(entry["path"], "xx/SA-1/en@2026-01-01.xml")
        self.assertTrue(raw_file.as_posix().endswith("xx/SA-1/2026-01-01/sample_act.txt"))

    def test_only_filters_by_native_id(self) -> None:
        self.assertEqual(ingest("sample", fetch=True, only="NOPE", raw_root=self.raw, akn_root=self.akn), [])
        self.assertEqual(len(ingest("sample", only="SA-1", raw_root=self.raw, akn_root=self.akn)), 1)

    def test_pack_builds_from_akn_only_and_the_view_returns_the_sample_article(self) -> None:
        ingest("sample", fetch=True, raw_root=self.raw, akn_root=self.akn)
        out = self.root / "pack.db"
        self.assertEqual(build_from(load_all(self.akn), out, include_unsold=True), 2)
        con = sqlite3.connect(out)
        try:
            rows = con.execute("select jurisdiction, instrument_id, article, heading, language from articles").fetchall()
            tables = {r[0] for r in con.execute("select name from sqlite_master")}
            meta = dict(con.execute("select key, value from meta"))
            licences = {r[0] for r in con.execute("select id from licences")}
        finally:
            con.close()
        self.assertEqual(rows, [("XX", "SA-1", "1", "Purpose", "en"), ("XX", "SA-1", "2", "Definitions", "en")])
        for table in ("works", "expressions", "provisions", "licences", "concepts", "concept_members", "meta",
                      "articles"):
            self.assertIn(table, tables)
        # The EU-CH crosswalk table is gone; its pairs are concept members now.
        self.assertNotIn("crosswalk", tables)
        self.assertEqual(meta["schema_version"], "2")
        self.assertIn("sample-test", licences)

    def test_pack_cli_never_writes_live_or_default_pack_from_fixtures(self) -> None:
        ingest("sample", fetch=True, raw_root=self.raw, akn_root=self.akn)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        live = ROOT / "data" / "pack.db"
        refused_default = subprocess.run(
            [sys.executable, "-m", "citebot", "pack", "--akn", str(self.akn)], cwd=ROOT, env=env,
            capture_output=True, text=True,
        )
        self.assertEqual(refused_default.returncode, 2)
        self.assertIn("test fixtures", refused_default.stderr)
        refused_live = subprocess.run(
            [sys.executable, "-m", "citebot", "pack", "--akn", str(self.akn), "--out", str(live)], cwd=ROOT, env=env,
            capture_output=True, text=True,
        )
        self.assertEqual(refused_live.returncode, 2)
        self.assertIn("never writes the live", refused_live.stderr)
        out = self.root / "cli.db"
        built = subprocess.run(
            [sys.executable, "-m", "citebot", "pack", "--akn", str(self.akn), "--out", str(out)], cwd=ROOT, env=env,
            capture_output=True, text=True,
        )
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(out.exists())

    def test_convert_runs_without_network(self) -> None:
        @registry.register
        class Leaky(Converter):
            name, jurisdiction, licence_id = "leaky", "xx", "sample-test"

            def fetch(self, raw_dir):
                return []

            def convert(self, raw_paths):
                urllib.request.urlopen("https://example.invalid/", timeout=1)
                return []

        with mock.patch.object(registry, "converters", return_value=dict(registry.CONVERTERS)):
            with self.assertRaises((NetworkBlocked, urllib.error.URLError)) as caught:
                ingest("leaky", raw_root=self.raw, akn_root=self.akn)
        self.assertIn("may not use the network", str(caught.exception))

    def test_no_network_restores_sockets(self) -> None:
        import socket

        before = socket.create_connection
        with no_network():
            self.assertIsNot(socket.create_connection, before)
        self.assertIs(socket.create_connection, before)


class _Response(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None) -> None:
        super().__init__(body)
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetcherTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "a" / "law.xml"
        self.sleeps: list[float] = []
        self.now = [100.0]
        self.fetcher = Fetcher(sleep=self.sleeps.append, clock=lambda: self.now[0])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_user_agent_names_the_contact(self) -> None:
        with mock.patch.dict(os.environ, {"ONFILE_CONTACT": "ops@example.invalid"}):
            self.assertEqual(user_agent(), "Ocite/1.0 (+ops@example.invalid)")
            seen = []

            def fake(request, timeout=60):
                seen.append(request.get_header("User-agent"))
                return _Response(b"<law/>", headers={"ETag": '"v1"'})

            with mock.patch("urllib.request.urlopen", side_effect=fake):
                self.fetcher.get("https://example.invalid/law", self.dest)
        self.assertEqual(seen, ["Ocite/1.0 (+ops@example.invalid)"])

    def test_one_request_per_second_by_default(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=60: _Response(b"x")):
            self.fetcher.get("https://example.invalid/1", self.dest)
            self.now[0] += 0.25
            self.fetcher.get("https://example.invalid/2", self.dest.with_name("b.xml"))
        self.assertEqual(self.sleeps, [0.75])

    def test_a_site_limit_stricter_than_one_per_second_is_kept(self) -> None:
        self.assertEqual(Fetcher(min_interval=3.0).min_interval, 3.0)
        self.assertEqual(Fetcher(min_interval=0.1).min_interval, 1.0)

    def test_retries_with_backoff_and_retry_after(self) -> None:
        calls = []

        def flaky(request, timeout=60):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
            if len(calls) == 2:
                raise urllib.error.HTTPError(request.full_url, 429, "slow down", {"Retry-After": "7"}, None)
            return _Response(b"ok")

        with mock.patch("urllib.request.urlopen", side_effect=flaky):
            result = self.fetcher.get("https://example.invalid/law", self.dest)
        self.assertEqual(len(calls), 3)
        self.assertIn(2.0, self.sleeps)   # backoff after the 503
        self.assertIn(7.0, self.sleeps)   # Retry-After honoured on the 429
        self.assertTrue(result.changed)

    def test_unchanged_files_are_skipped(self) -> None:
        sent_headers = []

        def first(request, timeout=60):
            return _Response(b"<law/>", headers={"ETag": '"v1"', "Last-Modified": "Mon, 23 Nov 2026 10:00:00 GMT"})

        def not_modified(request, timeout=60):
            sent_headers.append((request.get_header("If-none-match"), request.get_header("If-modified-since")))
            raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)

        with mock.patch("urllib.request.urlopen", side_effect=first):
            self.assertTrue(self.fetcher.get("https://example.invalid/law", self.dest).changed)
        mtime = self.dest.stat().st_mtime_ns
        with mock.patch("urllib.request.urlopen", side_effect=not_modified):
            result = self.fetcher.get("https://example.invalid/law", self.dest)
        self.assertFalse(result.changed)
        self.assertEqual(sent_headers, [('"v1"', "Mon, 23 Nov 2026 10:00:00 GMT")])
        # A server without ETag support sends the same bytes again: not rewritten.
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=60: _Response(b"<law/>")):
            self.assertFalse(self.fetcher.get("https://example.invalid/law", self.dest).changed)
        self.assertEqual(self.dest.stat().st_mtime_ns, mtime)


if __name__ == "__main__":
    unittest.main()
