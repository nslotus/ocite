"""pack --strict, the startup guard, update with its diff report, swap and rollback.
Everything runs in temp dirs with a fixture registry; data/ is never touched."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import concepts, jurisdictions, strict, update
from citebot.ingest.run import ingest, load_all, load_edges
from citebot.model import Expression, Provision, Work
from citebot.pack import UnpublishablePack, build_from, require_strict
from citebot.test_port import _write_raw

TODAY = date(2026, 11, 26)


def _registry(root: Path, required: tuple[str, ...]) -> Path:
    """Only the Swiss registry, with just these instruments, all required."""
    raw = json.loads((jurisdictions.REGISTRY / "ch.json").read_text(encoding="utf-8"))
    raw["instruments"] = [dict(item, required=True) for item in raw["instruments"] if item["native_id"] in required]
    folder = root / "registry"
    folder.mkdir()
    (folder / "ch.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return folder


class _Base(unittest.TestCase):
    required: tuple[str, ...] = ("955.0",)

    def setUp(self) -> None:
        self.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        patcher = mock.patch.object(jurisdictions, "REGISTRY", _registry(self.root, self.required))
        patcher.start()
        jurisdictions.reload()
        self.addCleanup(jurisdictions.reload)
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"ONFILE_DEMO": ""})
        env.start()
        self.addCleanup(env.stop)
        self.data = self.root / "data"
        self.raw_folder = self.data / "raw" / "ch" / "955.0" / "2026-10-01"
        _write_raw(self.raw_folder)
        ingest("fedlex", raw_root=self.data / "raw", akn_root=self.data / "akn")
        self.members = self.root / "members.json"
        self.members.write_text(json.dumps({"members": [], "rejected": []}), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _build(self, out: Path, **flags) -> tuple[int, str, str]:
        from citebot.__main__ import build_pack

        akn = self.data / "akn"
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = build_pack(load_all(akn), load_edges(akn), out, **flags)
        return code, out_buf.getvalue(), err_buf.getvalue()


class StrictMissingTest(_Base):
    required = ("955.0", "235.1")

    def test_a_required_act_missing_from_akn_fails_and_is_named(self) -> None:
        out = self.root / "pack.db"
        code, _out, err = self._build(out, strict=True)
        self.assertEqual(code, 1)
        self.assertIn("required instrument missing: CH FADP/DSG (235.1)", err)
        self.assertNotIn("955.0", err)
        self.assertFalse(strict.is_strict(out))


class StrictTest(_Base):
    def test_a_complete_pack_passes_and_is_stamped(self) -> None:
        out = self.root / "pack.db"
        code, printed, err = self._build(out, strict=True)
        self.assertEqual(code, 0, err)
        self.assertIn("Strict: passed", printed)
        self.assertTrue(strict.is_strict(out))

    def test_each_rule_fails_on_its_own(self) -> None:
        out = self.root / "pack.db"
        self._build(out)
        self.assertTrue(strict.check(out, TODAY).passed)
        # Older than max_age_days (400): fetched today, checked five years on.
        self.assertTrue(any("days ago (limit 400 days)" in p for p in strict.check(out, date(2031, 1, 1)).problems))
        con = sqlite3.connect(out)
        con.execute("update licences set terms_checked_on = '' where id = 'fedlex-publv'")
        child = con.execute("select eid from provisions where parent_eid <> '' order by id limit 1").fetchone()[0]
        con.execute("update provisions set text = '' where eid = ?", (child,))
        con.execute("insert into meta (key, value) values ('unpublishable', '1')")
        con.commit()
        con.close()
        problems = strict.check(out, TODAY).problems
        self.assertIn("licence fedlex-publv: terms_checked_on is empty", problems)
        # Only a top-level article may be empty (repealed); a footnote or paragraph may not.
        self.assertTrue(any(f"provision {child} has empty text" in p for p in problems))
        self.assertIn("meta unpublishable is set", problems)
        # The repealed Art. 9 (empty body) is not a problem: the registry reads it as repealed.
        self.assertFalse(any("art_9 " in p for p in problems))

    def test_a_duplicated_eid_is_listed_before_the_build(self) -> None:
        work = Work("/akn/ch/act/2000-01-01/1.1", "ch", "act", "1.1", "T", "Test")
        expression = Expression("/akn/ch/act/2000-01-01/1.1/de@2026-01-01", work.work_uri, "de", "2026-01-01", True,
                                licence_id="fedlex-publv")
        twice = [Provision(expression.expr_uri, "art_1", "Art. 1", "", "eins"),
                 Provision(expression.expr_uri, "art_1", "Art. 1", "", "zwei")]
        self.assertEqual(strict.check_records([(work, expression, twice)]),
                         [f"{expression.expr_uri}: eId art_1 appears 2 times"])

    def test_include_unsold_keeps_the_mark_and_can_never_pass(self) -> None:
        akn = self.root / "sample"
        ingest("sample", fetch=True, raw_root=self.root / "sraw", akn_root=akn)
        out = self.root / "unsold.db"
        records = load_all(self.data / "akn") + load_all(akn)
        self.assertGreater(build_from(records, out), 0)
        self.assertEqual([licence for _u, licence, _n in build_from.left_out], ["sample-test"])
        self.assertTrue(strict.check(out, TODAY).passed)
        build_from(records, out, include_unsold=True)
        self.assertIn("meta unpublishable is set (sample-test)", strict.check(out, TODAY).problems)


class StartupGuardTest(_Base):
    def test_servers_refuse_a_pack_without_strict_unless_demo(self) -> None:
        from citebot.api import create_app

        out = self.root / "pack.db"
        self._build(out)
        with mock.patch.dict(os.environ, {"CITE_PACK": str(out)}):
            with self.assertRaisesRegex(UnpublishablePack, "pack --strict"):
                require_strict()
            with self.assertRaises(UnpublishablePack):
                create_app()
            with mock.patch.dict(os.environ, {"ONFILE_DEMO": "1"}):
                require_strict()
            strict.stamp(out)
            require_strict()
            create_app()


class UpdateTest(_Base):
    def _run(self, **extra) -> update.Result:
        return update.run(data=self.data, today=TODAY, fetch=False, members=self.members, **extra)

    def test_first_run_swaps_in_a_strict_pack_then_no_changes(self) -> None:
        first = self._run()
        self.assertTrue(first.passed and first.swapped, first.problems)
        self.assertTrue(strict.is_strict(self.data / "pack.db"))
        again = self._run()
        self.assertTrue(again.passed)
        self.assertFalse(again.swapped)
        text = again.report.read_text(encoding="utf-8")
        self.assertEqual(again.report.name, "diff-2026-11-26.md")
        self.assertIn("No changes.", text)
        self.assertIn("pack.db was not replaced", text)

    def test_a_changed_article_is_diffed_its_member_unverified_and_the_old_pack_kept(self) -> None:
        self._run()
        con = sqlite3.connect(self.data / "pack.db")
        uri = con.execute("select work_uri from works where native_id = '955.0'").fetchone()[0]
        con.close()
        verified = {"concept_id": "aml-cft", "work_uri": uri, "eid": "art_8", "role": "requires", "confidence": 1.0,
                    "status": "verified", "method": "human", "verified_by": "blockchain-lugano",
                    "verified_on": "2026-11-01", "note": "Test member."}
        self.members.write_text(json.dumps({"members": [verified], "rejected": []}), encoding="utf-8")
        de = self.raw_folder / "de.xml"
        de.write_text(de.read_text(encoding="utf-8").replace("<p>Neu.</p>", "<p>Neu gefasst.</p>"), encoding="utf-8")
        ingest("fedlex", raw_root=self.data / "raw", akn_root=self.data / "akn")
        result = self._run()
        self.assertTrue(result.swapped, result.problems)
        text = result.report.read_text(encoding="utf-8")
        self.assertIn("## CH AMLA/GwG (955.0)", text)
        self.assertIn("- changed art_8: [-Neu.-] {+Neu gefasst.+}", text)
        self.assertIn(f"- aml-cft|{uri}|art_8 (was verified)", text)
        self.assertNotIn("No changes.", text)
        member = concepts.load_members(self.members)[0]
        self.assertEqual((member.status, member.verified_by), ("unverified", ""))
        self.assertIn("Text changed in the update of 2026-11-26", member.note)
        self.assertEqual([p.name for p in update.dated_packs(self.data)], ["pack.2026-11-26.db"])
        # The swapped-in pack carries the member as unverified.
        con = sqlite3.connect(self.data / "pack.db")
        self.assertEqual(con.execute("select status from concept_members").fetchall(), [("unverified",)])
        con.close()

    def test_a_failed_strict_check_never_swaps_and_says_what_would_change(self) -> None:
        self._run()
        before = (self.data / "pack.db").read_bytes()
        de = self.raw_folder / "de.xml"
        de.write_text(de.read_text(encoding="utf-8").replace("<p>Neu.</p>", "<p>Anders.</p>"), encoding="utf-8")
        ingest("fedlex", raw_root=self.data / "raw", akn_root=self.data / "akn")
        with mock.patch.object(strict, "check", return_value=strict.Report(problems=["broken on purpose"])):
            result = self._run()
        self.assertFalse(result.passed or result.swapped)
        self.assertEqual((self.data / "pack.db").read_bytes(), before)
        text = result.report.read_text(encoding="utf-8")
        self.assertIn("Strict check: FAILED", text)
        self.assertIn("- broken on purpose", text)
        self.assertIn("changed art_8", text)

    def test_rollback_restores_the_previous_pack(self) -> None:
        self._run()
        first = (self.data / "pack.db").read_bytes()
        de = self.raw_folder / "de.xml"
        de.write_text(de.read_text(encoding="utf-8").replace("<p>Neu.</p>", "<p>Zweite Fassung.</p>"), encoding="utf-8")
        ingest("fedlex", raw_root=self.data / "raw", akn_root=self.data / "akn")
        self.assertTrue(self._run().swapped)
        second = (self.data / "pack.db").read_bytes()
        self.assertNotEqual(first, second)
        restored, passed = update.rollback(self.data)
        self.assertEqual(restored.name, "pack.2026-11-26.db")
        self.assertTrue(passed)
        self.assertEqual((self.data / "pack.db").read_bytes(), first)
        self.assertEqual((self.data / update.ROLLED_BACK).read_bytes(), second)
        self.assertEqual(update.dated_packs(self.data), [])
        with self.assertRaises(FileNotFoundError):
            update.rollback(self.data)


class SwapTest(unittest.TestCase):
    def test_only_the_last_three_dated_packs_are_kept_and_a_same_day_copy_is_not_overwritten(self) -> None:
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            for day in ("2026-10-01", "2026-10-08", "2026-10-15", "2026-11-26"):
                (data / f"pack.{day}.db").write_text(day, encoding="utf-8")
            (data / "pack.db").write_text("live", encoding="utf-8")
            (data / "pack.next.db").write_text("next", encoding="utf-8")
            backup = update.swap(data, TODAY)
            self.assertEqual(backup.name, "pack.2026-11-26-2.db")
            self.assertEqual([p.name for p in update.dated_packs(data)],
                             ["pack.2026-10-15.db", "pack.2026-11-26.db", "pack.2026-11-26-2.db"])
            self.assertEqual((data / "pack.2026-11-26.db").read_text(encoding="utf-8"), "2026-11-26")
            self.assertEqual(backup.read_text(encoding="utf-8"), "live")
            self.assertEqual((data / "pack.db").read_text(encoding="utf-8"), "next")
            self.assertFalse((data / "pack.next.db").exists())


class ReportTest(unittest.TestCase):
    def test_later_versions_are_listed_and_the_text_diff_is_short(self) -> None:
        with TemporaryDirectory() as tmp:
            path = update.write_report(
                Path(tmp) / "diff.md", update.Diff([], []), TODAY, True, False, [],
                [{"jurisdiction": "ch", "native_id": "955.0", "date": "2027-01-01", "source": "Fedlex consolidation x"}],
                [], False,
            )
            text = path.read_text(encoding="utf-8")
        self.assertIn("No changes.", text)
        self.assertIn("- CH AMLA/GwG (955.0): from 2027-01-01 (Fedlex consolidation x)", text)
        long_old = " ".join(f"w{i}" for i in range(400))
        clipped = update.short_diff(long_old, long_old.replace("w200", "neu"))
        self.assertIn("[-w200-] {+neu+}", clipped)
        self.assertLess(len(clipped), 420)


class PresentationTest(unittest.TestCase):
    def test_only_the_look_of_the_text_is_ignored(self) -> None:
        same = [("up to EUR 1500000 .", "up to EUR 1 500 000."), ("When adopting", "‘When adopting"),
                ("of the Council ,", "of the Council ( *1 ),"), ("of the Council ;", "of the Council ( 2 );"),
                ("Subject matter`", "Subject matter'")]
        different = [("paragraphs 2 to 5", "paragraphs 2, 3 and 4"), ("Article 6(1)", "Article 6(2)"),
                     ("EUR 15 000", "EUR 150 000"), ("(a) rules", "(b) rules")]
        for old, new in same:
            self.assertTrue(update.presentation_only(old, new), (old, new))
        for old, new in different:
            self.assertFalse(update.presentation_only(old, new), (old, new))
        self.assertFalse(update.presentation_only("same", "same"))


class PresentationDiffTest(_Base):
    def test_a_presentation_only_change_is_counted_not_listed_and_keeps_members_verified(self) -> None:
        first = update.run(data=self.data, today=TODAY, fetch=False, members=self.members)
        self.assertTrue(first.swapped)
        con = sqlite3.connect(self.data / "pack.db")
        uri = con.execute("select work_uri from works where native_id = '955.0'").fetchone()[0]
        con.close()
        member = {"concept_id": "aml-cft", "work_uri": uri, "eid": "art_8", "role": "requires", "confidence": 1.0,
                  "status": "verified", "method": "human", "verified_by": "blockchain-lugano",
                  "verified_on": "2026-11-01", "note": "Test member."}
        self.members.write_text(json.dumps({"members": [member], "rejected": []}), encoding="utf-8")
        de = self.raw_folder / "de.xml"
        de.write_text(de.read_text(encoding="utf-8").replace("<p>Neu.</p>", "<p>„Neu .</p>"), encoding="utf-8")
        ingest("fedlex", raw_root=self.data / "raw", akn_root=self.data / "akn")
        result = update.run(data=self.data, today=TODAY, fetch=False, members=self.members)
        text = result.report.read_text(encoding="utf-8")
        self.assertIn("No changes in wording.", text)
        self.assertIn("1 provision(s) differ only in presentation", text)
        self.assertIn("- presentation only, not listed: 1 provision(s)", text)
        self.assertNotIn("changed art_8", text)
        self.assertEqual(result.diff.members, [])
        self.assertEqual(concepts.load_members(self.members)[0].status, "verified")


class SameDayBackupTest(unittest.TestCase):
    def test_an_identical_copy_from_the_day_before_is_the_backup_too(self) -> None:
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            for day in ("2026-11-15", "2026-11-24"):
                (data / f"pack.{day}.db").write_text(day, encoding="utf-8")
            (data / "pack.db").write_text("live", encoding="utf-8")
            (data / "pack.2026-11-26.db").write_text("live", encoding="utf-8")
            (data / "pack.next.db").write_text("next", encoding="utf-8")
            self.assertEqual(update.swap(data, date(2026, 11, 27)).name, "pack.2026-11-26.db")
            self.assertEqual(len(update.dated_packs(data)), 3)

    def test_a_copy_made_by_hand_today_is_the_backup_so_nothing_older_is_pruned(self) -> None:
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            for day in ("2026-11-15", "2026-11-24"):
                (data / f"pack.{day}.db").write_text(day, encoding="utf-8")
            (data / "pack.db").write_text("live", encoding="utf-8")
            (data / "pack.2026-11-26.db").write_text("live", encoding="utf-8")  # step 1, by hand
            (data / "pack.next.db").write_text("next", encoding="utf-8")
            backup = update.swap(data, TODAY)
            self.assertEqual(backup.name, "pack.2026-11-26.db")
            self.assertEqual([p.name for p in update.dated_packs(data)],
                             ["pack.2026-11-15.db", "pack.2026-11-24.db", "pack.2026-11-26.db"])
            self.assertEqual((data / "pack.db").read_text(encoding="utf-8"), "next")


if __name__ == "__main__":
    unittest.main()
