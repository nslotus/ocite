"""Turkish acts: the tr-lcg converter on real rows (citebot/fixtures/tr), the licence gate,
the unpublishable pack, and Turkish replies (language line first, labels as printed,
nothing translated). No network."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import turkish
from citebot.ingest import run
from citebot.ingest.registry import LicenceError, load_licences
from citebot.ingest.run import UncheckedIntoTracked, ingest, load_all, load_edges
from citebot.ingest.tr_lcg import TrLcgConverter
from citebot.pack import UncheckedLicence, UnpublishablePack, build_from, is_unpublishable, require_publishable

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tr" / "lcg_rows.json"

_SOURCE_SCHEMA = """
create table provisions (
    id integer primary key, parent_id integer, country_code text, oid text, depth_name text,
    instrument_type text, jurisdiction text, cite text, heading text, provision_label text,
    enacted_source text, stat_cite text, enacted_date date, status text, language text,
    is_authoritative boolean, canonical_uri text
);
create table provision_texts (
    id integer primary key, provision_id integer, language text, text_content text,
    is_authoritative boolean, version_date date, content_hash text
);
create table provision_edges (
    id integer primary key, source_id integer, target_id integer, target_raw text, edge_type text,
    extraction_method text, resolution_kind text, confidence real
);
"""


def fixture_db(path: Path, extra_texts: list[tuple] = ()) -> Path:
    """The fixture rows as an lcg-shaped SQLite db."""
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    con = sqlite3.connect(path)
    con.executescript(_SOURCE_SCHEMA)
    for table in ("provisions", "provision_texts", "provision_edges"):
        for row in rows[table]:
            columns = ", ".join(row)
            marks = ", ".join("?" for _ in row)
            con.execute(f"insert into {table} ({columns}) values ({marks})", tuple(row.values()))
    for provision_oid, text, version in extra_texts:
        (provision_id,) = con.execute("select id from provisions where oid = ?", (provision_oid,)).fetchone()
        con.execute(
            "insert into provision_texts (provision_id, language, text_content, is_authoritative, version_date) "
            "values (?, 'tr', ?, 1, ?)",
            (provision_id, text, version),
        )
    con.commit()
    con.close()
    return path


class _Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = fixture_db(self.root / "lcg.db")
        self.env = mock.patch.dict(os.environ, {"TR_DB": str(self.db)})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def converted(self, converter: TrLcgConverter | None = None):
        converter = converter or TrLcgConverter()
        return converter, converter.convert(converter.raw_files(self.root))

    def unpublishable_pack(self) -> Path:
        akn = self.root / "akn"
        ingest("tr-lcg", raw_root=self.root / "raw", akn_root=akn, allow_unchecked_licence=True)
        out = self.root / "pack.db"
        build_from(load_all(akn), out, edges=load_edges(akn), allow_unchecked=True, include_unsold=True)
        return out


class ConverterTest(_Fixture):
    def test_work_expression_and_eids_follow_the_akn_rules(self) -> None:
        converter, out = self.converted()
        work, expression, provisions = next(record for record in out if record[0].native_id == "6698")
        self.assertEqual(work.work_uri, "/akn/tr/act/2016-03-24/6698")
        self.assertEqual((work.jurisdiction, work.native_id, work.short_name), ("tr", "6698", "KVKK"))
        self.assertEqual(work.official_languages, ("tr",))
        self.assertEqual(expression.expr_uri, "/akn/tr/act/2016-03-24/6698/tr@2026-09-14")
        self.assertEqual((expression.language, expression.authoritative), ("tr", True))
        self.assertEqual(expression.source_url, "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.6698.pdf")
        self.assertEqual(expression.licence_id, "tr-mevzuat")
        self.assertEqual([p.eid for p in provisions], ["art_9", "art_11", "art_gecici_1"])
        self.assertEqual([p.num for p in provisions], ["Madde 9", "Madde 11", "Geçici Madde 1"])
        self.assertEqual(provisions[1].heading, "İlgili kişinin hakları")
        self.assertIn("MADDE 11- (1) Herkes, veri sorumlusuna başvurarak", provisions[1].text)

    def test_laws_not_in_the_corpus_are_reported_missing(self) -> None:
        converter, _out = self.converted()
        self.assertEqual(converter.missing,
                         ["SPKn (Law No. 6362)", "MASAK Law (Law No. 5549)", "Banking Law (Law No. 5411)"])
        self.assertIn("Missing laws: SPKn (Law No. 6362), MASAK Law (Law No. 5549), Banking Law (Law No. 5411)",
                      converter.messages)

    def test_a_missing_corpus_reports_every_law(self) -> None:
        with mock.patch.dict(os.environ, {"TR_DB": str(self.root / "nope.db")}):
            converter, out = self.converted()
        self.assertEqual(out, [])
        self.assertEqual(len(converter.missing), 5)

    def test_reference_edges_are_kept_with_the_cited_article(self) -> None:
        converter, _out = self.converted()
        edge, = converter.edges
        self.assertEqual(edge["edge_type"], "references")
        self.assertEqual(edge["source_oid"], "tur.kurum_yonetmeligi.5.40863.md-2")
        self.assertEqual((edge["target_work_uri"], edge["target_eid"]), ("/akn/tr/act/2016-03-24/6698", "art_9"))

    def test_the_newest_text_in_force_is_kept(self) -> None:
        db = fixture_db(self.root / "versions.db", extra_texts=[
            ("tur.kanun.5.6698.md-11", "MADDE 11- (değişik) text of 2026-10-01", "2026-10-01"),
            ("tur.kanun.5.6698.md-11", "MADDE 11- not yet in force", "2027-01-01"),
        ])
        with mock.patch.dict(os.environ, {"TR_DB": str(db)}):
            from datetime import date

            _c, out = self.converted(TrLcgConverter(today=date(2026, 11, 25)))
        _work, expression, provisions = next(record for record in out if record[0].native_id == "6698")
        article = next(p for p in provisions if p.eid == "art_11")
        self.assertEqual((article.text, article.as_of), ("MADDE 11- (değişik) text of 2026-10-01", "2026-10-01"))
        self.assertEqual(expression.version_date, "2026-10-01")


class LicenceGateTest(_Fixture):
    def test_tr_mevzuat_is_listed_with_terms_unchecked(self) -> None:
        licence = load_licences()["tr-mevzuat"]
        self.assertEqual(licence["terms_checked_on"], "")

    def test_ingest_refuses_without_the_flag_and_writes_nothing(self) -> None:
        with self.assertRaisesRegex(LicenceError, "tr-mevzuat.*no terms_checked_on"):
            ingest("tr-lcg", raw_root=self.root / "raw", akn_root=self.root / "akn")
        self.assertFalse((self.root / "akn").exists())

    def test_cli_prints_the_licence_message_and_exits_2(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "TR_DB": str(self.db)}
        run_ = subprocess.run([sys.executable, "-m", "citebot", "ingest", "tr-lcg", "--akn", str(self.root / "akn")],
                              cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(run_.returncode, 2, run_.stderr)
        self.assertIn("Refused: Licence 'tr-mevzuat' has no terms_checked_on date", run_.stderr)

    def test_flag_writes_entries_marked_unchecked_and_never_into_tracked_akn(self) -> None:
        entries = ingest("tr-lcg", raw_root=self.root / "raw", akn_root=self.root / "akn",
                         allow_unchecked_licence=True)
        self.assertEqual([e["unchecked_licence"] for e in entries], [True, True])
        self.assertEqual(len(load_edges(self.root / "akn")), 1)
        with self.assertRaises(UncheckedIntoTracked):
            ingest("tr-lcg", raw_root=self.root / "raw", akn_root=run.AKN_ROOT, allow_unchecked_licence=True)

    def test_pack_refuses_unchecked_text_without_the_flag(self) -> None:
        akn = self.root / "akn"
        ingest("tr-lcg", raw_root=self.root / "raw", akn_root=akn, allow_unchecked_licence=True)
        with self.assertRaisesRegex(UncheckedLicence, "tr-mevzuat"):
            build_from(load_all(akn), self.root / "pack.db", include_unsold=True)

    def test_a_default_build_leaves_unsold_text_out_and_says_what(self) -> None:
        akn = self.root / "akn"
        ingest("tr-lcg", raw_root=self.root / "raw", akn_root=akn, allow_unchecked_licence=True)
        out = self.root / "default.db"
        self.assertEqual(build_from(load_all(akn), out, edges=load_edges(akn)), 0)
        self.assertEqual({licence for _uri, licence, _count in build_from.left_out}, {"tr-mevzuat"})
        self.assertFalse(is_unpublishable(out))
        con = sqlite3.connect(out)
        try:
            self.assertEqual(con.execute("select count(*) from works where jurisdiction = 'tr'").fetchone()[0], 0)
            self.assertEqual(con.execute("select count(*) from provision_edges").fetchone()[0], 0)
        finally:
            con.close()

    def test_pack_built_with_the_flag_is_unpublishable_and_keeps_edges(self) -> None:
        out = self.unpublishable_pack()
        self.assertTrue(is_unpublishable(out))
        con = sqlite3.connect(out)
        try:
            meta = dict(con.execute("select key, value from meta"))
            edges = con.execute("select edge_type, target_eid from provision_edges").fetchall()
            articles = con.execute("select jurisdiction, instrument_id, article, language from articles").fetchall()
        finally:
            con.close()
        self.assertEqual((meta["unpublishable"], meta["unchecked_licences"]), ("1", "tr-mevzuat"))
        self.assertEqual(edges, [("references", "art_9")])
        # Built in manifest order: /akn/tr/act/2013-06-20/6493 before /akn/tr/act/2016-03-24/6698.
        self.assertEqual(articles, [("TR", "6493", "38_39", "tr"), ("TR", "6493", "40_41", "tr"),
                                    ("TR", "6698", "9", "tr"), ("TR", "6698", "11", "tr"),
                                    ("TR", "6698", "gecici_1", "tr")])


class UnpublishablePackTest(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.pack = self.unpublishable_pack()
        self.served = mock.patch.dict(os.environ, {"CITE_PACK": str(self.pack)})
        self.served.start()
        os.environ.pop("ONFILE_DEMO", None)

    def tearDown(self) -> None:
        self.served.stop()
        super().tearDown()

    def test_api_refuses_to_start_outside_demo_mode(self) -> None:
        from citebot.api import create_app

        with self.assertRaisesRegex(UnpublishablePack, "unpublishable"):
            create_app()
        with mock.patch.dict(os.environ, {"ONFILE_DEMO": "1"}):
            self.assertIsNotNone(create_app())

    def test_mcp_and_bot_refuse_to_start_outside_demo_mode(self) -> None:
        from citebot import bot, mcp_server

        with mock.patch.object(mcp_server, "load_env"), self.assertRaisesRegex(SystemExit, "unpublishable"):
            mcp_server.main()
        with mock.patch.object(bot, "load_env"), self.assertRaisesRegex(SystemExit, "unpublishable"):
            bot.main(seconds=0)
        with self.assertRaises(UnpublishablePack):
            bot.bot_token()

    def test_only_onfile_demo_1_counts_as_demo(self) -> None:
        for value in ("", "0", "true", "demo"):
            with mock.patch.dict(os.environ, {"ONFILE_DEMO": value, "X402_MODE": "demo"}):
                with self.assertRaises(UnpublishablePack):
                    require_publishable()
        with mock.patch.dict(os.environ, {"ONFILE_DEMO": "1"}):
            require_publishable()

    def test_a_publishable_pack_is_not_affected(self) -> None:
        self.assertFalse(is_unpublishable(self.root / "missing.db"))
        sample_akn = self.root / "sample"
        ingest("sample", fetch=True, raw_root=self.root / "raw", akn_root=sample_akn)
        plain = self.root / "plain.db"
        build_from(load_all(sample_akn), plain)
        self.assertFalse(is_unpublishable(plain))
        require_publishable(plain)

    def test_cli_cite_refuses_then_answers_in_demo_mode(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "CITE_PACK": str(self.pack)}
        env.pop("ONFILE_DEMO", None)
        refused = subprocess.run([sys.executable, "-m", "citebot", "cite", "KVKK", "11"], cwd=ROOT, env=env,
                                 capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("unpublishable", refused.stderr)
        answered = subprocess.run([sys.executable, "-m", "citebot", "cite", "KVKK", "11"], cwd=ROOT,
                                  env={**env, "ONFILE_DEMO": "1"}, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(answered.returncode, 0, answered.stderr)
        lines = answered.stdout.splitlines()
        self.assertEqual(lines[0], turkish.TURKISH_TOP)
        self.assertIn("Madde 11 — İlgili kişinin hakları", lines)
        self.assertIn("Law No. 6698", lines)


class TurkishReplyTest(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.pack = self.unpublishable_pack()
        self.served = mock.patch.dict(os.environ, {"CITE_PACK": str(self.pack), "ONFILE_DEMO": "1",
                                                   "EMBEDDING_PROVIDER": "none"})
        self.served.start()

    def tearDown(self) -> None:
        self.served.stop()
        super().tearDown()

    def test_typed_citations_reach_the_article(self) -> None:
        from citebot.lookup import cite

        for typed in ("KVKK 11", "kvkk madde 11", "6698 11", "6698 sayılı Kanun Madde 11", "KVK Kanunu md. 11",
                      "Kişisel Verilerin Korunması Kanunu 11"):
            item = cite(typed)
            self.assertIsNotNone(item, typed)
            self.assertEqual((item.jurisdiction, item.instrument_id, item.article), ("TR", "6698", "11"), typed)
        self.assertEqual(cite("KVKK geçici 1").article, "gecici_1")
        self.assertIsNone(cite("KVKK 12"))

    def test_every_reply_starts_with_the_turkish_line_and_shows_the_label(self) -> None:
        from citebot.core import article_dict
        from citebot.lookup import cite, render_named
        from citebot.present import full_text_chunks, paid_card, preview_block

        item = cite("KVKK 11")
        self.assertTrue(render_named(item).startswith(turkish.TURKISH_TOP + "\n"))
        card = paid_card(item)
        self.assertTrue(card.startswith(f"<i>{turkish.TURKISH_TOP}</i>"))
        self.assertIn("<b>KVKK · Madde 11 — İlgili kişinin hakları</b>", card)
        self.assertIn("mevzuat.gov.tr", card)
        self.assertNotIn("EUR-Lex", card)
        self.assertTrue(full_text_chunks(item)[0].startswith(f"<i>{turkish.TURKISH_TOP}</i>"))
        self.assertIn(turkish.TURKISH_TOP, preview_block(1, item))
        shown = article_dict(item)
        self.assertEqual(list(shown)[:2], ["language_note", "label"])
        self.assertEqual((shown["language_note"], shown["label"], shown["language"]),
                         (turkish.TURKISH_TOP, "Madde 11", "tr"))

    def test_turkish_text_keeps_every_word(self) -> None:
        from citebot.lookup import cite
        from citebot.present import body_text

        item = cite("KVKK 11")
        self.assertEqual(body_text(item).split(), item.text.split())
        self.assertIn("\nç) Yurt içinde veya yurt dışında", body_text(item))

    def test_english_question_finds_the_turkish_article_by_keyword(self) -> None:
        from citebot.core import search

        found = search("can personal data be transferred abroad")
        self.assertEqual((found[0].jurisdiction, found[0].article), ("TR", "9"))

    def test_turkish_law_is_not_offered_an_eu_or_swiss_equivalent(self) -> None:
        from citebot.ask import on_equivalent

        self.assertIn("not offered for this text", on_equivalent("KVKK", "11").text)

    def test_buttons_round_trip_every_article_key_and_never_offer_explain_or_equivalent(self) -> None:
        import json as _json

        from citebot import ask
        from citebot.lookup import cite

        for typed, key in (("KVKK 11", "11"), ("KVKK geçici 1", "gecici_1")):
            item = cite(typed)
            unlocked = ask.on_unlock(item.instrument_id, item.article)
            invoice = unlocked.invoice
            self.assertTrue(invoice.body.startswith(f"<i>{turkish.TURKISH_TOP}</i>"))
            with mock.patch.object(ask, "llm_configured", return_value=True):
                keyboard = ask.followup_keyboard(_json.loads(invoice.follow))
            buttons = [button for row in keyboard["inline_keyboard"] for button in row]
            self.assertEqual([b["text"] for b in buttons], ["Show full text", "Related", "🔔 Watch changes"])
            for button in buttons:
                data = button["callback_data"]
                self.assertLessEqual(len(data.encode("utf-8")), 64, data)
                _kind, _side, instrument, article = data.split(":", 3)
                again = cite(f"{instrument} {article}")
                self.assertEqual((again.jurisdiction, again.article), ("TR", key), data)

    def test_explain_is_refused_for_turkish_text(self) -> None:
        from citebot import ask

        with mock.patch.object(ask, "llm_configured", return_value=True), \
                mock.patch.object(ask, "explain_text") as explain:
            reply = ask.on_explain("6698", "11")
        explain.assert_not_called()
        self.assertIn("Turkish only", reply.text)


class LabelTest(unittest.TestCase):
    def test_labels_and_keys(self) -> None:
        self.assertEqual(turkish.label("11"), "Madde 11")
        self.assertEqual(turkish.label("35b"), "Madde 35/B")
        self.assertEqual(turkish.label("gecici_11"), "Geçici Madde 11")
        self.assertEqual(turkish.label("ek_1"), "Ek Madde 1")
        self.assertEqual(turkish.label("mukerrer_8"), "Mükerrer Madde 8")
        self.assertEqual(turkish.article_key("35/A"), "35a")
        self.assertEqual(turkish.article_key("Geçici Madde 11"), "gecici_11")
        self.assertEqual(turkish.article_key("ek madde 1"), "ek_1")
        self.assertEqual(turkish.eid_suffix("md-35-b"), "35b")
        self.assertEqual(turkish.eid_suffix("mkr-8"), "mukerrer_8")
        self.assertIsNone(turkish.eid_suffix("bolum-birinci"))

    def test_registry_names_the_five_acts_and_the_crypto_amendment(self) -> None:
        self.assertEqual([a["number"] for a in turkish.acts()], ["6362", "5549", "6698", "6493", "5411"])
        self.assertEqual([a["short"] for a in turkish.acts()],
                         ["SPKn", "MASAK Law", "KVKK", "Payments Law", "Banking Law"])
        self.assertIn("7518", turkish.act("6362")["amended_by"])
        self.assertEqual(turkish.parse_cite("SPKn 35/B"), ("6362", "35b"))
        self.assertEqual(turkish.parse_cite("MASAK Law geçici 1"), ("5549", "gecici_1"))
        self.assertIsNone(turkish.parse_cite("GDPR 17"))


class RangeAndSplitTest(_Fixture):
    """6493 Art. 38–39 and 40–41: printed as ranges, and the corpus split one sentence across them."""

    def setUp(self) -> None:
        super().setUp()
        self.pack = self.unpublishable_pack()
        self.served = mock.patch.dict(os.environ, {"CITE_PACK": str(self.pack), "ONFILE_DEMO": "1"})
        self.served.start()

    def tearDown(self) -> None:
        self.served.stop()
        super().tearDown()

    def test_the_card_shows_the_whole_range_and_every_number_cites_it(self) -> None:
        from citebot.lookup import cite
        from citebot.present import header

        for typed in ("Payments Law 38", "Payments Law 39", "6493 38-39", "6493 38–39", "6493 38_39"):
            item = cite(typed)
            self.assertEqual((item.instrument_id, item.article), ("6493", "38_39"), typed)
        self.assertEqual(cite("Payments Law 41").article, "40_41")
        self.assertIsNone(cite("Payments Law 42"))
        self.assertIn("Madde 38–39", header(cite("Payments Law 39")))
        self.assertEqual(turkish.label("146_149"), "Madde 146–149")

    def test_a_sentence_split_across_two_articles_is_put_back_and_the_fake_heading_dropped(self) -> None:
        from citebot.lookup import cite

        first, second = cite("Payments Law 38"), cite("Payments Law 40")
        self.assertTrue(first.text.endswith("Türkiye Cumhuriyet Merkez\nBankası Kanunu ile ilgili olup yerine işlenmiştir.)"))
        self.assertTrue(second.text.startswith("MADDE 40 – 41 –"))
        self.assertEqual(second.heading, "")
        source = json.loads(FIXTURE.read_text(encoding="utf-8"))["provision_texts"]
        moved = " ".join(row["text_content"] for row in source if "MADDE 38" in row["text_content"]
                         or "MADDE 40" in row["text_content"])
        self.assertEqual(sorted((first.text + " " + second.text).split()), sorted(moved.split()),
                         "words were moved, never changed")

    def test_a_real_heading_is_never_moved(self) -> None:
        from citebot.lookup import cite

        self.assertEqual(cite("KVKK 11").heading, "İlgili kişinin hakları")


class SalesTest(_Fixture):
    """commercial_ok = 0: not cited, searched or matched outside demo mode. raw_resale_ok = 0:
    no bulk route."""

    def _publishable_tr_pack(self, commercial: int) -> Path:
        from citebot.ingest import registry

        rows = json.loads(registry.LICENCES_PATH.read_text(encoding="utf-8"))
        for row in rows["licences"]:
            if row["id"] == "tr-mevzuat":
                row.update(terms_checked_on="2026-11-25", commercial_ok=commercial)
        path = self.root / f"licences-{commercial}.json"
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(registry, "LICENCES_PATH", path):
            akn = self.root / f"akn-{commercial}"
            ingest("tr-lcg", raw_root=self.root / "raw", akn_root=akn)
            out = self.root / f"pack-{commercial}.db"
            build_from(load_all(akn), out, include_unsold=True)
        # Unsold text is only in a pack built with include_unsold, and such a pack is unpublishable.
        self.assertEqual(is_unpublishable(out), commercial == 0)
        if commercial == 0:
            # The second line of defence: a pack that holds unsold text without the mark (one
            # built before unsold text was left out) still never offers it outside demo mode.
            con = sqlite3.connect(out)
            con.execute("delete from meta where key in ('unpublishable', 'unsold_licences')")
            con.commit()
            con.close()
        from citebot import strict

        strict.stamp(out)
        return out

    def test_unsold_articles_are_held_but_never_offered_outside_demo(self) -> None:
        from citebot.core import cite_query, match_text, search

        pack = self._publishable_tr_pack(commercial=0)
        with mock.patch.dict(os.environ, {"CITE_PACK": str(pack), "EMBEDDING_PROVIDER": "none"}):
            os.environ.pop("ONFILE_DEMO", None)
            require_publishable()
            self.assertIsNone(cite_query("KVKK 11"))
            self.assertEqual(search("personal data abroad"), [])
            self.assertEqual(match_text("kişisel verilerin yurt dışına aktarılması açık rıza").named, [])
            con = sqlite3.connect(pack)
            try:
                from citebot.pack import unsold_licences

                self.assertEqual(unsold_licences(con), ["tr-mevzuat"])
                held = con.execute("select count(*) from articles where jurisdiction = 'TR'").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(held, 5, "still in the pack, only not offered")
            with mock.patch.dict(os.environ, {"ONFILE_DEMO": "1"}):
                self.assertEqual(cite_query("KVKK 11").article, "11")

    def test_a_sellable_licence_is_offered(self) -> None:
        from citebot.core import cite_query

        pack = self._publishable_tr_pack(commercial=1)
        with mock.patch.dict(os.environ, {"CITE_PACK": str(pack)}):
            os.environ.pop("ONFILE_DEMO", None)
            self.assertEqual(cite_query("KVKK 11").article, "11")

    def test_api_cite_of_an_unsold_article_is_a_free_miss(self) -> None:
        from fastapi.testclient import TestClient

        from citebot import billing
        from citebot.api import create_app

        pack = self._publishable_tr_pack(commercial=0)
        with mock.patch.dict(os.environ, {"CITE_PACK": str(pack), "BILLING_DB": str(self.root / "b.db")}):
            os.environ.pop("ONFILE_DEMO", None)
            _key, token = billing.create_key("t")
            client = TestClient(create_app())
            answer = client.get("/v1/cite", params={"instrument": "KVKK", "article": "11"},
                                headers={"X-API-Key": token})
        body = answer.json()
        self.assertFalse(body.get("held"), body)
        self.assertNotIn("Herkes, veri sorumlusuna", answer.text)

    def test_no_bulk_or_export_route_and_replies_are_capped(self) -> None:
        from citebot.api import create_app
        from citebot.core import match_text
        from citebot.mcp_server import TOOLS
        from citebot.pack import MAX_TEXTS_PER_REPLY, bulk_export_allowed

        from citebot import strict

        strict.stamp(self.root / "none.db")
        with mock.patch.dict(os.environ, {"CITE_PACK": str(self.root / "none.db")}):
            routes = {route.path for route in create_app().routes if hasattr(route, "methods")}
        # A new route must be reviewed against raw_resale_ok before it is added here.
        self.assertEqual(routes - {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}, {
            "/health", "/", "/v1/account", "/v1/credits/topup", "/v1/cite", "/v1/search", "/v1/match",
            "/v1/trip", "/v1/compare", "/telegram/{secret}", "/mcp",
            # Reviewed: metadata only (no article text) or a key with no balance.
            "/v1/instruments", "/llms.txt", "/v1/keys",
            "/v1/citations",  # one article's links: names, headings, source URLs and notices
        })
        self.assertFalse(any(word in path for path in routes for word in ("export", "dump", "bulk", "download")))
        self.assertEqual(sorted(tool["name"] for tool in TOOLS), ["cite", "compare", "match_document", "search"])
        pack = self.unpublishable_pack()
        con = sqlite3.connect(pack)
        try:
            self.assertFalse(bulk_export_allowed(con), "tr-mevzuat forbids raw resale")
        finally:
            con.close()
        from citebot.match import Named, Result

        many = Result(named=[Named("EU", "x", "t", str(n), "", "", "", "", 1) for n in range(12)], unnamed=[])
        with mock.patch("citebot.core.from_document", return_value=many):
            self.assertEqual(len(match_text("anything").named), MAX_TEXTS_PER_REPLY)


class SafeDemoTest(unittest.TestCase):
    """ONFILE_DEMO=1 shows unsold text, so no transport starts with it where real money can be taken."""

    SAFE = {"ONFILE_DEMO": "1", "X402_MODE": "demo", "X402_SETTLE": "", "PAY_TON_ADDRESS": "", "PAY_USDC_ADDRESS": ""}
    MONEY = ({"X402_MODE": "mainnet"}, {"X402_MODE": "testnet"}, {"PAY_TON_ADDRESS": "UQ-test-address"},
             {"PAY_USDC_ADDRESS": "0x000000000000000000000000000000000000beef"})

    def test_api_refuses_demo_with_real_money(self) -> None:
        from citebot.api import create_app

        with mock.patch.dict(os.environ, self.SAFE):
            self.assertIsNotNone(create_app())
            for money in self.MONEY:
                with mock.patch.dict(os.environ, money), self.assertRaisesRegex(UnpublishablePack, "real money"):
                    create_app()

    def test_mcp_refuses_demo_with_real_money(self) -> None:
        from citebot import mcp_server

        for money in self.MONEY:
            with mock.patch.dict(os.environ, {**self.SAFE, **money}), mock.patch.object(mcp_server, "load_env"):
                with self.assertRaisesRegex(SystemExit, "real money"):
                    mcp_server.main()

    def test_bot_refuses_demo_with_a_payment_address(self) -> None:
        from citebot import bot

        for money in self.MONEY:
            with mock.patch.dict(os.environ, {**self.SAFE, **money}), mock.patch.object(bot, "load_env"):
                with self.assertRaisesRegex(SystemExit, "real money"):
                    bot.main(seconds=0)
                with self.assertRaises(UnpublishablePack):
                    bot.bot_token()

    def test_without_demo_nothing_changes(self) -> None:
        from citebot.pack import require_safe_demo

        with mock.patch.dict(os.environ, {**self.SAFE, "ONFILE_DEMO": "", "X402_MODE": "mainnet",
                                          "PAY_USDC_ADDRESS": "0xabc"}):
            require_safe_demo()


class StemTest(_Fixture):
    def test_inflected_forms_share_a_stem(self) -> None:
        self.assertEqual(turkish.stem("verilerin"), turkish.stem("veri"))
        self.assertEqual(turkish.stem("verilerinin"), turkish.stem("veriler"))
        self.assertEqual(turkish.stem("kişisel"), "kişisel")
        self.assertEqual(turkish.stem("aktarılmasına"), turkish.stem("aktarılması"))

    def test_turkish_search_matches_across_suffixes(self) -> None:
        from citebot.core import search

        pack = self.unpublishable_pack()
        with mock.patch.dict(os.environ, {"CITE_PACK": str(pack), "ONFILE_DEMO": "1", "EMBEDDING_PROVIDER": "none"}):
            # Neither form is in the text as typed: it has "yurt dışına aktarılması".
            found = search("yurt dışı aktarılmasına")
        self.assertEqual((found[0].instrument_id, found[0].article), ("6698", "9"))


if __name__ == "__main__":
    unittest.main()
