"""Chunk 3: EU and Swiss law on converters. Fedlex AKN (SPARQL, eIds, footnotes as
notes, unofficial English), the lcg EU converter, the offline fallback, and the
footnotes and English button in replies. All offline, on fixtures."""

from __future__ import annotations

import json
import os
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.ingest.base import FetchResult
from citebot.ingest.fedlex import FedlexConverter, SparqlError, bindings, convert_file
from citebot.ingest.run import OfflineOnly, ingest, load_all
from citebot.match import Named
from citebot import strict
from citebot.pack import build_from, connect

_NS = 'xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0"'


def _note(text: str) -> str:
    return f"<authorialNote><p>{text}</p></authorialNote>"


def _akn(sr_title: str, stand: str, articles: str, enacted: str = "1997-10-10") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso {_NS}><act name="test">
<meta><identification source="#fedlex"><FRBRWork>
  <FRBRthis value="x"/><FRBRuri value="x"/><FRBRdate date="{enacted}" name="jolux:dateDocument"/>
</FRBRWork></identification></meta>
<preface><p><docTitle>{sr_title}</docTitle></p><p>(Testgesetz, TG)</p><p>vom 10. Oktober 1997 ({stand})</p></preface>
<body>{articles}</body></act></akomaNtoso>"""


DE_ARTICLES = (
    '<article eId="art_1"><num><b>Art. 1</b></num><heading>Gegenstand</heading>'
    '<paragraph eId="art_1/para_1"><num>1</num><content><p>Dieses Gesetz regelt'
    + _note("Fassung gemäss Ziff. I des BG vom 1. Jan. 2020.")
    + " die Aufsicht.</p></content></paragraph></article>"
    '<article eId="art_2_a"><num><b>Art. 2</b><i>a</i>' + _note("Eingefügt durch Ziff. I.") + "</num>"
    "<heading>Begriffe</heading><paragraph eId=\"art_2_a/para_1\"><content><blockList>"
    '<listIntroduction>Im Sinne dieses Gesetzes gelten als:</listIntroduction>'
    '<item eId="art_2_a/para_1/lbl_a"><num>a.</num><p>Banken;</p></item>'
    '<item eId="art_2_a/para_1/lbl_b"><num>b.</num><p>Händler.</p></item>'
    "</blockList></content></paragraph></article>"
    # Two letter suffixes: Art. 37gbis.
    '<article eId="art_37_g_bis"><num><b>Art. 37</b><i>g</i><sup>bis</sup></num><heading>Beschwerden</heading>'
    "<content><p>Beschwerde.</p></content></article>"
    # A range of repealed articles: not one citable article.
    '<article eId="art_3_6"><num><b>Art. 3–6</b>' + _note("Aufgehoben durch Ziff. II.") + "</num></article>"
    # A footnote that quotes an article with the same eId as the real Art. 8.
    '<article eId="art_7"><num><b>Art. 7</b></num><heading>Zweck</heading><content><p>Text sieben.'
    '<authorialNote><p>Alte Fassung:</p><article eId="art_8"><num>Art. 8</num><content><p>Alt.</p></content>'
    "</article></authorialNote></p></content></article>"
    '<article eId="art_8"><num><b>Art. 8</b></num><heading>Aufsicht</heading><content><p>Neu.</p></content></article>'
    # Repealed: kept, empty body, the footnote under it.
    '<article eId="art_9"><num><b>Art. 9</b>' + _note("Aufgehoben durch Anhang Ziff. 14.") + "</num></article>"
)

EN_ARTICLES = (
    '<article eId="art_1"><num><b>Art. 1</b></num><heading>Subject matter</heading>'
    '<paragraph eId="art_1/para_1"><num>1</num><content><p>This Act regulates'
    + _note("Amended by No I of the FA of 1 Jan. 2020.")
    + " supervision.</p></content></paragraph></article>"
)


def _info(sr: str = "955.0") -> dict:
    return {
        "sr": sr,
        "consolidation": "https://fedlex.data.admin.ch/eli/cc/1998/892_892_892/20261001",
        "date": "2026-10-01",
        "files": {"de": "https://fedlex.data.admin.ch/x/de/xml/a.xml", "en": "https://fedlex.data.admin.ch/x/en/xml/a.xml"},
    }


def _write_raw(folder: Path, sr: str = "955.0") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "de.xml").write_text(
        _akn("Bundesgesetz über die Bekämpfung der Geldwäscherei", "Stand am 1. Oktober 2026", DE_ARTICLES),
        encoding="utf-8",
    )
    (folder / "en.xml").write_text(
        _akn("Federal Act on Combating Money Laundering", "Status as of 1 October 2026", EN_ARTICLES),
        encoding="utf-8",
    )
    source = folder / "source.json"
    source.write_text(json.dumps(_info(sr)), encoding="utf-8")
    return source


def _sparql(rows: list[dict[str, str]], names: list[str]) -> str:
    return json.dumps({
        "head": {"vars": names},
        "results": {"bindings": [{k: {"type": "literal", "value": v} for k, v in row.items()} for row in rows]},
    })


class SparqlTest(unittest.TestCase):
    def test_sparql_json_is_read(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "reply.json"
            path.write_text(_sparql([{"cons": "c", "date": "2025-01-01"}], ["cons", "date"]), encoding="utf-8")
            self.assertEqual(bindings(path), [{"cons": "c", "date": "2025-01-01"}])

    def test_an_html_error_page_with_status_200_is_refused(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "reply.json"
            path.write_text("<!DOCTYPE html><html><body>Service temporarily unavailable</body></html>", encoding="utf-8")
            with self.assertRaises(SparqlError) as caught:
                bindings(path)
            self.assertIn("not SPARQL JSON", str(caught.exception))
            path.write_text(json.dumps({"results": {}}), encoding="utf-8")
            with self.assertRaises(SparqlError):
                bindings(path)


class _FakeFetcher:
    """Answers the two SPARQL queries and the XML downloads from memory."""

    def __init__(self, today_rows: dict[str, list[dict[str, str]]],
                 later_rows: dict[str, list[dict[str, str]]] | None = None) -> None:
        self.today_rows = today_rows
        self.later_rows = later_rows or {}
        self.queries: list[str] = []

    def get(self, url: str, dest: Path, headers: dict | None = None) -> FetchResult:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if "sparqlendpoint" in url:
            from urllib.parse import parse_qs, urlparse

            query = parse_qs(urlparse(url).query)["query"][0]
            self.queries.append(query)
            self.headers = headers
            if "dateApplicability" in query:
                sr = query.split('str(?notation) = "', 1)[1].split('"', 1)[0]
                table = self.later_rows if "?date >" in query else self.today_rows
                dest.write_text(_sparql(table.get(sr, []), ["cons", "date"]), encoding="utf-8")
            else:
                rows = [{"url": f"https://fedlex.data.admin.ch/f/{lang}/xml/a.xml"} for lang in ("de", "fr", "it", "en")]
                dest.write_text(_sparql(rows, ["url"]), encoding="utf-8")
        else:
            articles = EN_ARTICLES if "/en/" in url else DE_ARTICLES
            dest.write_text(_akn("Bundesgesetz", "Stand am 1. Januar 2025", articles), encoding="utf-8")
        return FetchResult(dest, True, 200)


class FedlexFetchTest(unittest.TestCase):
    def test_fetch_asks_for_the_consolidation_in_force_today_and_reads_file_urls(self) -> None:
        cons = "https://fedlex.data.admin.ch/eli/cc/2014/273/20250101"
        later = "https://fedlex.data.admin.ch/eli/cc/2014/273/20270101"
        fake = _FakeFetcher({"952.02": [{"cons": cons, "date": "2025-01-01"}]},
                            {"952.02": [{"cons": later, "date": "2027-01-01"}]})
        converter = FedlexConverter(today=date(2026, 11, 24), fetcher=fake)
        with TemporaryDirectory() as tmp, mock.patch("citebot.ingest.fedlex.CH_ACTS", ("952.02", "955.0")):
            paths = converter.fetch(Path(tmp))
            source = json.loads((Path(tmp) / "952.02" / "2025-01-01" / "source.json").read_text(encoding="utf-8"))
        # The date filter is in the query: a consolidation applying from 2027 is never chosen.
        current = [q for q in fake.queries if "dateApplicability" in q and "?date >" not in q]
        self.assertTrue(all('"2026-11-24"^^' in q and "?date <=" in q for q in current))
        self.assertIn("ORDER BY DESC(?date) LIMIT 1", current[0])
        self.assertEqual(fake.headers, {"Accept": "application/sparql-results+json"})
        self.assertEqual(source["consolidation"], cons)
        self.assertEqual(sorted(source["files"]), ["de", "en", "fr", "it"])
        self.assertEqual(source["files"]["de"], "https://fedlex.data.admin.ch/f/de/xml/a.xml")
        self.assertEqual(sum(1 for p in paths if p.name.endswith(".xml")), 4)
        self.assertIn("SR 955.0: no consolidation in force on 2026-11-24; skipped.", converter.messages)
        # Consolidations applying later are listed for the update report, not fetched.
        self.assertEqual([(f["native_id"], f["date"]) for f in converter.future], [("952.02", "2027-01-01")])
        self.assertFalse(any("20270101" in str(p) for p in paths))


class FedlexConvertTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.source = _write_raw(Path(self.tmp.name) / "955.0" / "2026-10-01")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_articles_by_eid_with_footnotes_as_notes(self) -> None:
        work, expression, provisions = convert_file(self.source.parent / "de.xml", _info(), "de")
        self.assertEqual(work.work_uri, "/akn/ch/act/1997-10-10/955.0")
        self.assertEqual(work.title, "Bundesgesetz über die Bekämpfung der Geldwäscherei (Testgesetz, TG)")
        self.assertEqual(expression.source_format, "akn")
        self.assertTrue(expression.authoritative)
        self.assertEqual(expression.licence_id, "fedlex-publv")
        articles = {p.eid: p for p in provisions if not p.parent_eid}
        # art_2_a is Art. 2a; art_3_6 (a range) is skipped; the quoted Art. 8 is not the real one.
        self.assertEqual(sorted(articles), ["art_1", "art_2a", "art_37gbis", "art_7", "art_8", "art_9"])
        self.assertEqual(articles["art_8"].text, "Neu.")
        self.assertEqual(articles["art_1"].as_of, "1. Oktober 2026")
        # The footnote number stays where Fedlex prints it; the wording is unchanged.
        self.assertEqual(articles["art_1"].text, "1 Dieses Gesetz regelt1 die Aufsicht.")
        self.assertEqual(articles["art_2a"].text, "Im Sinne dieses Gesetzes gelten als: a. Banken; b. Händler.")
        self.assertEqual(articles["art_9"].text, "")
        notes = [(p.eid, p.num, p.text) for p in provisions if p.parent_eid]
        # Running numbers across the act, as printed (the quoted note is no. 4).
        self.assertIn(("art_1__note_1", "1", "Fassung gemäss Ziff. I des BG vom 1. Jan. 2020."), notes)
        self.assertIn(("art_2a__note_2", "2", "Eingefügt durch Ziff. I."), notes)
        self.assertIn(("art_9__note_5", "5", "Aufgehoben durch Anhang Ziff. 14."), notes)
        self.assertFalse(any(eid.startswith("art_3") for eid, _n, _t in notes))

    def test_transitional_provisions_are_kept_outside_the_articles(self) -> None:
        path = self.source.parent / "de.xml"
        transitional = (
            '<transitional eId="disp_u1"><heading>Übergangsbestimmung zur Änderung vom 6. November 2019'
            + _note("AS 2019 4633") + '</heading><paragraph eId="disp_u1/para"><content><p>Schliesst sich ein '
            "Finanzintermediär an, so erstattet er Bericht.</p></content></paragraph></transitional>"
        )
        path.write_text(_akn("Verordnung", "Stand am 1. Oktober 2026", DE_ARTICLES + transitional), encoding="utf-8")
        _w, _e, provisions = convert_file(path, _info(), "de")
        found = {p.eid: p for p in provisions}
        self.assertEqual(found["trans_1"].heading, "Übergangsbestimmung zur Änderung vom 6. November 2019")
        self.assertEqual(found["trans_1"].text, "Schliesst sich ein Finanzintermediär an, so erstattet er Bericht.")
        self.assertEqual(found["trans_1__note_6"].text, "AS 2019 4633")
        self.assertEqual(found["trans_1__note_6"].parent_eid, "trans_1")
        # Last in order, after every article.
        self.assertEqual(max(p.sort_key for p in provisions if not p.parent_eid), found["trans_1"].sort_key)

    def test_a_number_suffix_misplaced_in_the_heading_goes_back_to_the_number(self) -> None:
        path = self.source.parent / "de.xml"
        twins = (
            '<article eId="art_10_z"><num><b>Art. 10</b><i>z</i></num><heading>Anlagen</heading>'
            "<content><p>Erste.</p></content></article>"
            '<article eId="art_10_z"><num><b>Art. 10</b><i>z</i></num><heading><sup>tredecies</sup>Wesentliche Mängel'
            "</heading><content><p>Zweite.</p></content></article>"
        )
        path.write_text(_akn("Verordnung", "Stand am 1. Oktober 2026", twins), encoding="utf-8")
        _w, _e, provisions = convert_file(path, _info(), "de")
        found = {p.eid: (p.num, p.heading, p.text) for p in provisions if not p.parent_eid}
        self.assertEqual(found["art_10z"], ("Art. 10z", "Anlagen", "Erste."))
        self.assertEqual(found["art_10ztredecies"], ("Art. 10ztredecies", "Wesentliche Mängel", "Zweite."))

    def test_english_is_an_unofficial_translation(self) -> None:
        _work, expression, _provisions = convert_file(self.source.parent / "en.xml", _info(), "en")
        self.assertFalse(expression.authoritative)
        self.assertEqual(expression.translation, "unofficial")
        self.assertEqual(expression.source_url, "https://www.fedlex.admin.ch/eli/cc/1998/892_892_892/en")

    def test_only_the_listed_articles_of_the_code_of_obligations(self) -> None:
        with mock.patch.dict("citebot.ingest.fedlex.CH_ARTICLES", {"955.0": frozenset({"2a"})}):
            _w, _e, provisions = convert_file(self.source.parent / "de.xml", _info(), "de")
        self.assertEqual({p.eid for p in provisions if not p.parent_eid}, {"art_2a"})


class _PortPackBase(unittest.TestCase):
    """A pack from the Fedlex converter: German in the view, footnotes and English on the side."""

    def setUp(self) -> None:
        self.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        _write_raw(root / "raw" / "ch" / "955.0" / "2026-10-01")
        # A French expression too: official, but ranked after German.
        fr = root / "raw" / "ch" / "955.0" / "2026-10-01" / "fr.xml"
        fr.write_text(_akn("Loi", "état le 1er octobre 2026", DE_ARTICLES.replace("Neu.", "Nouveau.")), encoding="utf-8")
        info = _info()
        info["files"]["fr"] = "https://fedlex.data.admin.ch/x/fr/xml/a.xml"
        (root / "raw" / "ch" / "955.0" / "2026-10-01" / "source.json").write_text(json.dumps(info), encoding="utf-8")
        ingest("fedlex", raw_root=root / "raw", akn_root=root / "akn")
        self.pack = root / "pack.db"
        build_from(load_all(root / "akn"), self.pack)
        strict.stamp(self.pack)
        patcher = mock.patch.dict(os.environ, {"CITE_PACK": str(self.pack)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()


class PortPackTest(_PortPackBase):
    def test_view_shows_german_articles_only(self) -> None:
        con = connect(self.pack)
        try:
            rows = con.execute("select article, language, text from articles order by id").fetchall()
        finally:
            con.close()
        self.assertEqual([r[0] for r in rows], ["1", "2a", "37gbis", "7", "8", "9"])
        self.assertEqual({r[1] for r in rows}, {"de"})
        self.assertIn(("8", "de", "Neu."), rows)

    def test_footnotes_and_english_for_an_article(self) -> None:
        from citebot.lookup import cite, notes_for, translation_of

        item = cite("GwG 1")
        self.assertEqual(notes_for(item), [("1", "Fassung gemäss Ziff. I des BG vom 1. Jan. 2020.")])
        english = translation_of(item, "en")
        self.assertEqual(english.language, "en")
        self.assertEqual(english.heading, "Subject matter")
        self.assertEqual(english.url, "https://www.fedlex.admin.ch/eli/cc/1998/892_892_892/en#art_1")
        self.assertEqual(notes_for(english), [("1", "Amended by No I of the FA of 1 Jan. 2020.")])
        self.assertIsNone(translation_of(cite("GwG 8"), "en"))
        # A number with two letter suffixes is citable (and so is its Show full text button).
        self.assertEqual(cite("GwG 37gbis").heading, "Beschwerden")
        repealed = cite("GwG 9")
        self.assertEqual(repealed.text, "")
        self.assertEqual(notes_for(repealed), [("5", "Aufgehoben durch Anhang Ziff. 14.")])

    def test_cards_show_footnotes_and_the_english_label(self) -> None:
        from citebot.ask import card_for, followup_keyboard, on_english, article_follow
        from citebot.lookup import cite
        from citebot.jurisdictions import top_line
        from citebot.present import ENGLISH_TOP

        GERMAN_TOP = top_line("CH", "de")

        item = cite("GwG 1")
        card = card_for(item)
        self.assertIn(GERMAN_TOP, card)
        self.assertIn("<i>Footnotes</i>\n1 Fassung gemäss Ziff. I des BG vom 1. Jan. 2020.", card)
        english = on_english(item)
        # The translation card says whose text and that it is unofficial (generic language line).
        self.assertTrue(english.text.startswith("<i>Swiss text in English (unofficial translation)</i>"))
        self.assertIn("This Act regulates1 supervision.", english.text)
        self.assertNotIn(GERMAN_TOP, english.text)
        keyboard = followup_keyboard(json.loads(article_follow([item])))
        labels = [button["text"] for row in keyboard["inline_keyboard"] for button in row]
        self.assertIn(ENGLISH_TOP, labels)
        # No English expression for Art. 8: no button.
        keyboard = followup_keyboard(json.loads(article_follow([cite("GwG 8")])))
        labels = [button["text"] for row in keyboard["inline_keyboard"] for button in row]
        self.assertNotIn(ENGLISH_TOP, labels)

    def test_english_button_only_after_payment(self) -> None:
        from citebot.ask import article_follow
        from citebot.bot import _dispatch, _init_orders
        from citebot.lookup import cite
        from citebot.present import ENGLISH_TOP

        with mock.patch.dict(os.environ, {"ORDERS_DB": str(Path(self.tmp.name) / "orders.db")}):
            _init_orders()
            self.assertIn("paid for", _dispatch(42, "en:CH:955.0:1").text)
            con = sqlite3.connect(os.environ["ORDERS_DB"])
            con.execute(
                "insert into orders (id, chat_id, request, body, follow, charge_id) values (?,?,?,?,?,?)",
                ("o1", 42, "GwG 1", "card", article_follow([cite("GwG 1")]), "demo-charge"),
            )
            con.commit()
            con.close()
            reply = _dispatch(42, "en:CH:955.0:1")
            # The translation card says whose text and that it is unofficial (generic language line).
            self.assertTrue(reply.text.startswith("<i>Swiss text in English (unofficial translation)</i>"))
            # The paid check still matches the article although its ref now carries "en".
            self.assertIn("Footnotes", _dispatch(42, "full:CH:955.0:1").text)
            self.assertIn("paid for", _dispatch(7, "en:CH:955.0:1").text)


class RepealedTest(_PortPackBase):
    """A repealed article (empty body, "Aufgehoben" footnote) is free and left out of search."""

    def test_unlock_gives_the_free_card_without_an_invoice(self) -> None:
        from citebot.ask import on_unlock
        from citebot.jurisdictions import top_line
        from citebot.present import REPEALED_LABEL

        GERMAN_TOP = top_line("CH", "de")

        reply = on_unlock("955.0", "9")
        self.assertIsNone(reply.invoice)
        self.assertIsNone(reply.pending)
        self.assertTrue(reply.html)
        self.assertIn(f"<b>{REPEALED_LABEL}</b>", reply.text)
        self.assertIn(GERMAN_TOP, reply.text)
        self.assertIn("<i>Footnotes</i>\n5 Aufgehoben durch Anhang Ziff. 14.", reply.text)
        # An article with text is still paid.
        self.assertIsNotNone(on_unlock("955.0", "8").invoice)

    def test_a_direct_quote_sends_the_card_and_no_invoice(self) -> None:
        from citebot import bot
        from citebot.present import REPEALED_LABEL

        with mock.patch.object(bot, "_send") as send, mock.patch.object(bot, "_invoice") as invoice:
            bot._quote("123:test", 42, "GwG 9")
        invoice.assert_not_called()
        self.assertIn(REPEALED_LABEL, send.call_args.args[2])
        self.assertTrue(send.call_args.kwargs.get("html"))
        with mock.patch.object(bot, "_send"), mock.patch.object(bot, "_invoice") as invoice:
            bot._quote("123:test", 42, "GwG 8")
        invoice.assert_called_once()

    def test_search_leaves_repealed_articles_out(self) -> None:
        from citebot.crosswalk import _held
        from citebot.match import _rows, is_repealed

        con = connect(self.pack)
        try:
            searched = {row[3] for row in _rows(con)}
            everything = {row[3] for row in _rows(con, include_repealed=True)}
            held = _held(con, "CH", "955.0", "9")
        finally:
            con.close()
        self.assertNotIn("9", searched)
        self.assertIn("8", searched)
        self.assertIn("9", everything)
        # Asked for by number, it is still there.
        self.assertTrue(is_repealed(held))

    def test_api_cite_of_a_repealed_article_is_free(self) -> None:
        from fastapi.testclient import TestClient

        from citebot.api import create_app
        from citebot.billing import create_key

        with mock.patch.dict(os.environ, {"BILLING_DB": str(Path(self.tmp.name) / "billing.db"),
                                          "ORDERS_DB": str(Path(self.tmp.name) / "orders.db"),
                                          "X402_MODE": "demo", "FREE_TIER_CALLS": "0",
                                          "X402_ALLOW_UNSETTLED": "1"}):
            _key, token = create_key("agent")
            client = TestClient(create_app())
            headers = {"Authorization": f"Bearer {token}"}
            repealed = client.get("/v1/cite", params={"instrument": "955.0", "article": "9"}, headers=headers)
            self.assertEqual(repealed.status_code, 200)
            self.assertTrue(repealed.json()["article"]["repealed"])
            self.assertFalse(repealed.json()["charged"])
            # An article with text needs payment once the free tier is used up.
            self.assertEqual(
                client.get("/v1/cite", params={"instrument": "955.0", "article": "8"}, headers=headers).status_code, 402
            )


class EuLcgTest(unittest.TestCase):
    def test_eu_converter_repairs_headings_and_reports_original_only_acts(self) -> None:
        from citebot.ingest.eu_lcg import EuLcgConverter

        self.assertTrue(EuLcgConverter.offline_only)
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "lcg_eu.db"
            con = sqlite3.connect(db)
            con.execute("create table provisions (id integer primary key, oid text, heading text, depth_name text)")
            con.execute("create table provision_texts (provision_id integer, text_content text, version_date text, language text)")
            con.execute("insert into provisions values (1, 'eu.consol.32016R0679', 'Regulation (EU) 2016/679', 'act')")
            con.execute("insert into provisions values (2, 'eu.consol.32016R0679.art.17', 'Right to erasure (', 'article')")
            con.execute("insert into provision_texts values (2, ?, '2016-05-04', 'EN')",
                        ("Article 17 Right to erasure ('right to be forgotten') 1. The data subject ...",))
            con.execute("insert into provisions values (3, 'eu.act.32022R2554', 'Regulation (EU) 2022/2554', 'act')")
            con.execute("insert into provisions values (4, 'eu.act.32022R2554.art.1', 'Subject matter', 'article')")
            con.execute("insert into provision_texts values (4, 'Article 1 Subject matter 1. This Regulation', '2022-12-27', 'EN')")
            con.commit()
            con.close()
            with mock.patch.dict(os.environ, {"EU_DB": str(db)}), \
                    mock.patch("citebot.ingest.eu_lcg.EU", {"gdpr": "32016R0679", "dora": "32022R2554"}):
                converter = EuLcgConverter()
                out = converter.convert(converter.raw_files(Path(tmp)))
        by_celex = {work.native_id: (expression, provisions) for work, expression, provisions in out}
        gdpr, provisions = by_celex["2016/679"] if "2016/679" in by_celex else next(iter(by_celex.values()))
        self.assertEqual(gdpr.work_uri, "/akn/eu/act/regulation/2016/679")
        self.assertEqual(gdpr.expr_uri, "/akn/eu/act/regulation/2016/679/en@2016-05-04")
        self.assertTrue(gdpr.consolidated)
        self.assertEqual(gdpr.licence_id, "eurlex-2011-833")
        self.assertEqual(provisions[0].heading, "Right to erasure (right to be forgotten)")
        dora = [e for e, _p in by_celex.values() if "2022/2554" in e.work_uri][0]
        self.assertFalse(dora.consolidated)
        self.assertTrue(any("original Official Journal text" in m and "32022R2554" in m for m in converter.messages))
        self.assertFalse(any("32016R0679" in m for m in converter.messages))


class OfflineFlagTest(unittest.TestCase):
    def test_the_txt_fallback_needs_offline(self) -> None:
        with TemporaryDirectory() as tmp:
            with self.assertRaises(OfflineOnly):
                ingest("fedlex-txt", raw_root=Path(tmp) / "raw", akn_root=Path(tmp) / "akn")
            self.assertFalse((Path(tmp) / "akn").exists())

    def test_cli_refuses_without_offline(self) -> None:
        from citebot.__main__ import _ingest

        with TemporaryDirectory() as tmp, mock.patch("sys.stderr"):
            self.assertEqual(_ingest(["fedlex-txt", "--raw", str(Path(tmp) / "r"), "--akn", str(Path(tmp) / "a")]), 2)


def setUpModule() -> None:
    # Searches are counted; keep that out of the real orders database.
    from tempfile import mkdtemp
    from unittest import mock

    global _ORDERS
    _ORDERS = mock.patch.dict(os.environ, {"ORDERS_DB": os.path.join(mkdtemp(), "orders.db")})
    _ORDERS.start()


def tearDownModule() -> None:
    _ORDERS.stop()


if __name__ == "__main__":
    unittest.main()
