"""EU consolidated versions from Cellar: the licence, the listing, fetch choices, and the CONVEX
parser. A hand-written page; no network."""

from __future__ import annotations

import json
import sqlite3
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.ingest import eu_cellar
from citebot.ingest.base import FetchResult
from citebot.ingest.eu_cellar import EuCellarConverter, consolidations, convert_page
from citebot.ingest.registry import load_licences
from citebot.model import Expression, Provision, Work, eu_work, expr_uri
from citebot.pack import build_from

AI = "32024R1689"
PAGE = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><body>
<p class="arrow"><a title="32024R1689">▼B</a></p>
<div class="eli-main-title" id="tit_1"><p class="title-doc-first">REGULATION (EU) 2024/1689</p>
<p class="title-doc-first">laying down harmonised rules on artificial intelligence</p></div>
<div class="eli-subdivision" id="enc_1">
<p class="title-division-1">CHAPTER I</p>
<div class="eli-subdivision" id="art_1">
  <p class="title-article-norm">Article 1</p>
  <div class="eli-title" id="art_1.tit_1"><p class="stitle-article-norm">Subject matter</p></div>
  <div class="norm"><span class="no-parag">1. </span><div class="norm inline-element">The purpose of this Regulation.</div></div>
  <p class="modref"><a title="32026R1744: REPLACED">▼M1</a></p>
  <div class="norm"><span class="no-parag">2. </span><div class="norm inline-element">It lays down
     <div class="grid-container grid-list"><div class="list grid-list-column-1"><span>(a) </span></div>
     <div class="grid-list-column-2"><p class="norm">rules for ►M1 small mid-cap enterprises ◄;</p></div></div>
  </div></div>
</div>
<p class="title-division-1">CHAPTER II</p>
<p class="title-division-2">PROHIBITED PRACTICES</p>
<div class="eli-subdivision" id="art_4a">
  <p class="title-article-norm">Article 4a</p>
  <div class="eli-title"><p class="stitle-article-norm">Bias detection</p></div>
  <div class="norm">Providers may process special categories of data.</div>
</div>
</div>
<div class="eli-subdivision" id="fnp_1"><p>This Regulation shall be binding in its entirety.</p></div>
<div class="eli-container" id="anx_I"><p>ANNEX I</p></div>
</body></html>"""


def _info(when: str = "2026-07-27") -> dict:
    return {"celex": AI, "consolidation": f"0{AI[1:]}-{when.replace('-', '')}", "date": when, "oj_date": "2024-06-13",
            "page": "page.xhtml"}


class LicenceTest(unittest.TestCase):
    def test_cellar_is_recorded_with_the_eurlex_basis_and_footer(self) -> None:
        licences = load_licences()
        cellar, eurlex = licences["eu-cellar"], licences["eurlex-2011-833"]
        self.assertEqual(cellar["commercial_ok"], 1)
        self.assertEqual(cellar["terms_checked_on"], "2026-11-26")
        self.assertIn("2011/833/EU", cellar["name"])
        self.assertIn("CC BY 4.0", cellar["name"])
        self.assertEqual((cellar["attribution"], cellar["notice"]), (eurlex["attribution"], eurlex["notice"]))
        self.assertIn("basis: same documents as EUR-Lex; confirmation requested from "
                      "op-copyright@publications.europa.eu", cellar["usage_note"])


class ParseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.page = Path(self.tmp.name) / "page.xhtml"
        self.page.write_text(PAGE, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_articles_are_read_without_markers_or_chapter_titles(self) -> None:
        work, expression, provisions = convert_page(self.page, _info(), "eu-cellar")
        self.assertEqual(work.work_uri, "/akn/eu/act/regulation/2024/1689")
        self.assertEqual(work.title, "Regulation (EU) 2024/1689 laying down harmonised rules on artificial intelligence")
        self.assertEqual((expression.expr_uri, expression.consolidated, expression.licence_id),
                         ("/akn/eu/act/regulation/2024/1689/en@2026-07-27", True, "eu-cellar"))
        self.assertEqual(expression.source_url, "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02024R1689-20260727")
        self.assertEqual([p.eid for p in provisions], ["art_1", "art_4a"])
        first, inserted = provisions
        self.assertEqual(first.heading, "Subject matter")
        self.assertEqual(first.text, "Article 1 Subject matter 1. The purpose of this Regulation. 2. It lays down "
                                     "(a) rules for small mid-cap enterprises;")
        self.assertEqual(inserted.text, "Article 4a Bias detection Providers may process special categories of data.")
        for provision in provisions:
            for mark in ("▼", "►", "◄", "M1", "CHAPTER", "ANNEX", "binding"):
                self.assertNotIn(mark, provision.text)

    def test_a_page_without_articles_is_none(self) -> None:
        self.page.write_text("<html><body><p>Not found</p></body></html>", encoding="utf-8")
        self.assertIsNone(convert_page(self.page, _info(), "eu-cellar"))

    def test_the_consolidated_version_is_current_and_the_oj_text_stays_older(self) -> None:
        cellar = convert_page(self.page, _info(), "eu-cellar")
        uri, doc_type, native = eu_work(AI)
        oj = Expression(expr_uri(uri, "en", "2024-06-13"), uri, "en", "2024-06-13", True, licence_id="eurlex-2011-833",
                        source_format="lcg")
        original = (Work(uri, "eu", doc_type, native, "AI Act", "Regulation (EU) 2024/1689"), oj,
                    [Provision(oj.expr_uri, "art_1", "Article 1", "Subject matter", "Article 1 Subject matter Old.")])
        out = Path(self.tmp.name) / "pack.db"
        build_from([original, cellar], out)
        con = sqlite3.connect(out)
        try:
            shown = con.execute("select article, text from articles order by id").fetchall()
            held = con.execute("select version_date, consolidated, licence_id from expressions order by version_date").fetchall()
        finally:
            con.close()
        self.assertEqual([article for article, _text in shown], ["1", "4a"])
        self.assertTrue(shown[0][1].endswith("small mid-cap enterprises;"))
        self.assertEqual(held, [("2024-06-13", 0, "eurlex-2011-833"), ("2026-07-27", 1, "eu-cellar")])


def _oj(adopted: str) -> str:
    """A cut-down Official Journal page: its own class names, a footnote link and a signature after the article."""
    return f"""<html><body><div class="eli-main-title" id="tit_1"><p class="oj-doc-ti">REGULATION (EU) 2022/0001</p>
<p class="oj-doc-ti">of {adopted}</p><p class="oj-doc-ti">on a test</p></div>
<div class="eli-subdivision" id="art_1"><p class="oj-ti-art">Article 1</p>
<div class="eli-title" id="art_1.tit_1"><p class="oj-sti-art">Subject matter</p></div>
<p class="oj-normal">Rules of the Council\xa0<a id="ntc1" href="#ntr1">(<span class="oj-super oj-note-tag">1</span>)</a>, above 10<span class="oj-super">25</span>.</p></div>
<div class="eli-subdivision" id="fnp_1"><p class="oj-normal">Done at Brussels.</p></div>
<p class="oj-note">(1) OJ C 1.</p></body></html>"""


OJ_PAGES = {"32022R2554": _oj("14 December 2022"), "32022R0858": _oj("30 May 2022")}


class OfficialJournalTest(unittest.TestCase):
    def test_title_heading_footnote_and_power(self) -> None:
        with TemporaryDirectory() as tmp:
            page = Path(tmp) / "oj.xhtml"
            page.write_text(_oj("14 December 2022"), encoding="utf-8")
            info = {"celex": "32022R2554", "consolidation": "32022R2554", "date": "2022-12-14", "original": True}
            work, expression, provisions = convert_page(page, info, "eu-cellar")
        self.assertEqual(work.title, "Regulation (EU) 2022/0001 of 14 December 2022 on a test")
        self.assertFalse(expression.consolidated)
        self.assertEqual(provisions[0].heading, "Subject matter")
        self.assertEqual(provisions[0].text, "Article 1 Subject matter Rules of the Council, above 10^25.")
        self.assertEqual(eu_cellar.document_date(work.title), "2022-12-14")

    def test_a_title_box_with_a_plain_class_still_gives_the_heading(self) -> None:
        with TemporaryDirectory() as tmp:
            page = Path(tmp) / "page.xhtml"
            page.write_text(PAGE.replace('<p class="stitle-article-norm">Subject matter</p>',
                                         '<p class="norm">Subject matter</p>'), encoding="utf-8")
            self.assertEqual(convert_page(page, _info(), "eu-cellar")[2][0].heading, "Subject matter")

    def test_the_closing_arrow_keeps_the_next_capital_and_cellar_notes_go(self) -> None:
        text = eu_cellar._text('<p>►M3 By 3 July \u25c4 In the case of the Council\xa0(<a href="#E0001" id="src.E0001">'
                               ' <span class="superscript">1</span> </a>) or \u25bcB Member States</p>')
        self.assertEqual(text, "By 3 July In the case of the Council or Member States")


class _Fake:
    """Answers the listing query and the page downloads; 404 for the pages in `missing`."""

    def __init__(self, listed: list[str], missing: set[str] = frozenset()) -> None:
        self.listed, self.missing = listed, missing
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, dest: Path, headers: dict | None = None) -> FetchResult:
        self.calls.append((url, headers or {}))
        dest.parent.mkdir(parents=True, exist_ok=True)
        if "sparql" in url:
            rows = [{"celex": {"type": "literal", "value": value}} for value in self.listed]
            dest.write_text(json.dumps({"head": {"vars": ["celex"]}, "results": {"bindings": rows}}), encoding="utf-8")
        else:
            cons = url.rsplit("/", 1)[1]
            if cons in self.missing:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            dest.write_text(OJ_PAGES[cons] if cons in OJ_PAGES else PAGE, encoding="utf-8")
        return FetchResult(dest, True, 200)


class FetchTest(unittest.TestCase):
    def test_listing_is_grouped_by_act_oldest_first(self) -> None:
        found = consolidations(["02024R1689-20260727", "02024R1689-20240712", "not-a-celex", "02022R2554-20221227"])
        self.assertEqual(found, {"32024R1689": [("02024R1689-20240712", "2024-07-12"), ("02024R1689-20260727", "2026-07-27")],
                                 "32022R2554": [("02022R2554-20221227", "2022-12-27")]})

    def test_fetch_takes_the_version_in_force_lists_later_ones_and_reads_the_oj_text_otherwise(self) -> None:
        targets = ["32024R1689", "32022R2554", "32023R1113", "32022R0858", "32016R0679"]
        fake = _Fake(["02024R1689-20240712", "02024R1689-20260727", "02024R1689-20270101", "02022R2554-20221227",
                      "02023R1113-20230609", "02016R0679-20160504", "02016R0679-20250101"],
                     missing={"02022R2554-20221227", "02016R0679-20250101"})
        converter = EuCellarConverter(today=date(2026, 11, 26), fetcher=fake, celexes=targets)
        with TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"EU_DB": str(Path(tmp) / "none.db")}):
            stale = Path(tmp) / "32016R0679" / "source.json"
            stale.parent.mkdir(parents=True)
            stale.write_text("{}", encoding="utf-8")
            paths = converter.fetch(Path(tmp))
            names = sorted(path.name for path in paths if path.name != "source.json")
            self.assertFalse(stale.exists())
            converted = converter.convert(paths)
        self.assertEqual(names, ["02023R1113-20230609.xhtml", "02024R1689-20260727.xhtml",
                                 "32022R0858.oj.xhtml", "32022R2554.oj.xhtml"])
        held = {w.native_id: (e.version_date, e.consolidated) for w, e, _p in converted}
        self.assertEqual(held, {"32024R1689": ("2026-07-27", True), "32023R1113": ("2023-06-09", True),
                                "32022R2554": ("2022-12-14", False), "32022R0858": ("2022-05-30", False)})
        self.assertEqual(converter.future, [{"jurisdiction": "eu", "native_id": AI, "date": "2027-01-01",
                                             "source": "EUR-Lex consolidated version 02024R1689-20270101"}])
        joined = "\n".join(converter.messages)
        self.assertIn("32016R0679: Cellar has no English XHTML for 02016R0679-20250101, which is later than "
                      "the original; left out", joined)
        pages = [(url, headers) for url, headers in fake.calls if "sparql" not in url]
        self.assertEqual(pages[0], ("http://publications.europa.eu/resource/celex/02024R1689-20260727",
                                    {"Accept": "application/xhtml+xml", "Accept-Language": "eng"}))
        self.assertEqual(sum(1 for url, _h in fake.calls if "sparql" in url), 1)

    def test_a_late_only_consolidation_without_english_leaves_the_act_out(self) -> None:
        fake = _Fake(["02022R2554-20250101"], missing={"02022R2554-20250101"})
        converter = EuCellarConverter(today=date(2026, 11, 26), fetcher=fake, celexes=["32022R2554"])
        with TemporaryDirectory() as tmp:
            self.assertEqual(converter.fetch(Path(tmp)), [])
        self.assertIn("older wording is not served", "\n".join(converter.messages))

    def test_polite_by_default(self) -> None:
        self.assertEqual(EuCellarConverter.min_interval, 2.0)
        from citebot.ingest.base import user_agent

        with mock.patch.dict("os.environ", {"ONFILE_CONTACT": "ops@example.invalid"}):
            self.assertEqual(user_agent(), "Ocite/1.0 (+ops@example.invalid)")


if __name__ == "__main__":
    unittest.main()
