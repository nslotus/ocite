"""Schema v2: AKN URIs and eIds, and the "articles" view returning exactly the old rows."""

from __future__ import annotations

import os
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from citebot.model import (
    Expression,
    Provision,
    Work,
    check_jurisdiction,
    eid,
    eid_number,
    eu_work,
    expr_uri,
    sha256,
    sort_key,
    work_uri,
)
from citebot.pack import article_select, build, connect, schema_version
from citebot.sources import eli_from_celex, eurlex_url, fedlex_links

ROOT = Path(__file__).resolve().parents[1] / "data"
COLUMNS = "jurisdiction, instrument_id, title, article, heading, text, text_date, url, consolidated, language, eli"
KEYS = (("EU", "32016R0679", "17"), ("CH", "235.1", "6"), ("CH", "955.0", "12"))


class UriTest(unittest.TestCase):
    def test_work_uris(self) -> None:
        self.assertEqual(eu_work("32016R0679"), ("/akn/eu/act/regulation/2016/679", "regulation", "32016R0679"))
        self.assertEqual(eu_work("32015L2366")[0], "/akn/eu/act/directive/2015/2366")
        self.assertEqual(work_uri("ch", "2018-06-15", "954.1"), "/akn/ch/act/2018-06-15/954.1")
        self.assertEqual(work_uri("gb", "ukpga", "2000", "8"), "/akn/gb/act/ukpga/2000/8")
        self.assertEqual(work_uri("ae-adgm", "2015", "4"), "/akn/ae-adgm/act/2015/4")
        with self.assertRaises(ValueError):
            eu_work("52020PC0595")  # a proposal, not an act

    def test_jurisdictions_are_lower_case_iso_or_eu_or_sub_codes(self) -> None:
        for good in ("eu", "ch", "gb", "ae-adgm", "ae-difc", "ae-du"):
            self.assertEqual(check_jurisdiction(good), good)
        for bad in ("EU", "CH", "che", "ae_adgm", "", "a"):
            with self.assertRaises(ValueError):
                check_jurisdiction(bad)
        with self.assertRaises(ValueError):
            work_uri("CH", "954.1")

    def test_expression_uri(self) -> None:
        work = "/akn/eu/act/regulation/2016/679"
        self.assertEqual(expr_uri(work, "en", "2016-05-04"), work + "/en@2016-05-04")
        for language, when in (("eng", "2016-05-04"), ("EN", "2016-05-04"), ("en", "4. Mai 2016")):
            with self.assertRaises(ValueError):
                expr_uri(work, language, when)

    def test_eids(self) -> None:
        self.assertEqual(eid("17"), "art_17")
        self.assertEqual(eid("973d"), "art_973d")
        self.assertEqual(eid("17", "art", ("para", "1")), "art_17__para_1")
        self.assertEqual(eid("21", "sec"), "sec_21")
        self.assertEqual(eid("5", "reg"), "reg_5")
        self.assertEqual(eid("126z", "article"), "art_126z")
        self.assertEqual(eid_number("art_17__para_1"), "1")
        self.assertEqual(eid_number("art_973d"), "973d")
        with self.assertRaises(ValueError):
            eid("17", "chapter-ish")

    def test_sort_key_is_natural(self) -> None:
        numbers = ["10", "2a", "126z", "2", "1"]
        self.assertEqual(sorted(numbers, key=sort_key), ["1", "2", "2a", "10", "126z"])

    def test_dataclasses_check_themselves(self) -> None:
        work = "/akn/eu/act/regulation/2016/679"
        provision = Provision(work + "/en@2016-05-04", "art_17", "Article 17", "Right to erasure", "Text.")
        self.assertEqual(provision.text_hash, sha256("Text."))
        with self.assertRaises(ValueError):
            Expression(work + "/en@2016-05-05", work, "en", "2016-05-04", True)
        with self.assertRaises(ValueError):
            Work("/akn/ch/act/954.1", "eu", "act", "954.1", "FinIA", "Title")
        with self.assertRaises(ValueError):
            Work(work, "eu", "statute", "32016R0679", "GDPR", "Title")


class ViewFixtureTest(unittest.TestCase):
    """A v2 pack built from fixture sources returns the rows the v1 build produced."""

    def test_view_matches_the_old_columns_and_values(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            eu = root / "eu.db"
            _gdpr_17(eu)
            fedlex = root / "fedlex"
            fedlex.mkdir()
            _fedlex(fedlex / "SR_235.1_2025-07-07_de.txt", "Bundesgesetz über den Datenschutz", "25. September 2020",
                    "7. Juli 2025", "6", "Grundsätze", "1 Personendaten müssen rechtmässig bearbeitet werden.")
            _fedlex(fedlex / "SR_955.0_2026-10-01_de.txt", "Bundesgesetz über die Bekämpfung der Geldwäscherei",
                    "10. Oktober 1997", "1. Oktober 2026", "12", "Zuständigkeit", "Die Aufsicht liegt bei der FINMA.",
                    before=("1", "Gegenstand", "Dieses Gesetz regelt die Bekämpfung der Geldwäscherei."))
            pack = root / "pack.db"
            saved = {name: os.environ.get(name) for name in ("EU_DB", "FEDLEX_DIR")}
            os.environ["EU_DB"], os.environ["FEDLEX_DIR"] = str(eu), str(fedlex)
            try:
                build(pack, today=date(2026, 11, 24))
            finally:
                for name, value in saved.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
            con = connect(pack)
            try:
                self.assertEqual(schema_version(con), 2)
                kind = con.execute("select type from sqlite_master where name = 'articles'").fetchone()[0]
                self.assertEqual(kind, "view")
                got = {(r[0], r[1], r[3]): r for r in con.execute(f"select {COLUMNS} from articles")}
                self.assertEqual(con.execute("select count(*) from provisions").fetchone()[0], 4)
                works = dict(con.execute("select native_id, work_uri from works"))
                # The bot's own query still works on the view.
                self.assertEqual(len(con.execute(article_select(con)).fetchall()), 4)
            finally:
                con.close()
        gdpr_url = eurlex_url("32016R0679", True)
        fadp_url, fadp_eli = fedlex_links("235.1", "2025-07-07", "6")
        gwg_url, gwg_eli = fedlex_links("955.0", "2026-10-01", "12")
        self.assertEqual(got[("EU", "32016R0679", "17")], (
            "EU", "32016R0679", "Regulation (EU) 2016/679 (General Data Protection Regulation)", "17",
            "Right to erasure ('right to be forgotten')", "Article 17 Right to erasure 1. The data subject ...",
            "2016-05-04", gdpr_url, 1, "en", eli_from_celex("32016R0679"),
        ))
        self.assertEqual(got[("CH", "235.1", "6")], (
            "CH", "235.1", "Bundesgesetz über den Datenschutz", "6", "Grundsätze",
            "1 Personendaten müssen rechtmässig bearbeitet werden.", "7. Juli 2025", fadp_url, 1, "de", fadp_eli,
        ))
        self.assertEqual(got[("CH", "955.0", "12")], (
            "CH", "955.0", "Bundesgesetz über die Bekämpfung der Geldwäscherei", "12", "Zuständigkeit",
            "Die Aufsicht liegt bei der FINMA.", "1. Oktober 2026", gwg_url, 1, "de", gwg_eli,
        ))
        self.assertEqual(works["32016R0679"], "/akn/eu/act/regulation/2016/679")
        self.assertEqual(works["235.1"], "/akn/ch/act/2020-09-25/235.1")
        self.assertEqual(works["955.0"], "/akn/ch/act/1997-10-10/955.0")


@unittest.skipUnless(
    (ROOT / "pack.db").exists() and (ROOT / "pack.next.db").exists(), "needs data/pack.db and data/pack.next.db"
)
class RealPackTest(unittest.TestCase):
    """On this machine: the ported pack (converters, AKN) keeps every article of the live
    pack; EU text is unchanged and the heading is the one lookup used to repair."""

    def test_port_keeps_every_live_article(self) -> None:
        from citebot.lookup import repair_eu_heading

        old, new = connect(ROOT / "pack.db"), connect(ROOT / "pack.next.db")
        try:
            self.assertEqual(schema_version(new), 2)
            key = "select jurisdiction, instrument_id, article from articles"
            self.assertEqual(set(old.execute(key)) - set(new.execute(key)), set())
            query = f"select {COLUMNS} from articles where jurisdiction = ? and instrument_id = ? and article = ?"
            for jurisdiction, instrument, article in KEYS:
                before = old.execute(query, (jurisdiction, instrument, article)).fetchone()
                after = new.execute(query, (jurisdiction, instrument, article)).fetchone()
                self.assertIsNotNone(after, (jurisdiction, instrument, article))
                self.assertEqual(after[9], "en" if jurisdiction == "EU" else "de")
                if jurisdiction == "EU":
                    self.assertEqual(after[5], before[5])
                    self.assertEqual(after[4], repair_eu_heading(before[4], before[5]))
            self.assertEqual(new.execute("select heading from articles where jurisdiction = 'CH' "
                                         "and instrument_id = '955.0' and article = '12'").fetchone()[0], "Zuständigkeit")
        finally:
            old.close()
            new.close()


def _gdpr_17(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("create table provisions (id integer primary key, oid text, heading text, depth_name text)")
    con.execute("create table provision_texts (provision_id integer, text_content text, version_date text, language text)")
    root = "eu.consol.32016R0679"
    con.execute("insert into provisions values (1, ?, ?, 'act')",
                (root, "Regulation (EU) 2016/679 (General Data Protection Regulation)"))
    con.execute("insert into provisions values (2, ?, ?, 'article')",
                (root + ".art.17", "Right to erasure ('right to be forgotten')"))
    con.execute("insert into provision_texts values (2, ?, '2016-05-04', 'EN')",
                ("Article 17 Right to erasure 1. The data subject ...",))
    con.commit()
    con.close()


def _fedlex(
    path: Path, title: str, enacted_on: str, stand: str, article: str, heading: str, text: str,
    before: tuple[str, str, str] | None = None,
) -> None:
    # The Swiss parser reads footnote digits off article numbers and expects an act
    # to start at Art. 1, as real Fedlex files do.
    lines = [title, f"vom {enacted_on} (Stand am {stand})", ""]
    if before:
        lines += [f"Art. {before[0]} {before[1]}", before[2], ""]
    lines += [f"Art. {article} {heading}", text]
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
