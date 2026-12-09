"""Chunk 5: the jurisdiction registry, notices from the pack's licences table, country filters,
Jev cost control (candidate cap, cache, daily cap) and link-only cards. No network: Jev's
HTTP endpoint is faked, so the real cache and counter run."""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import jev, jurisdictions
from citebot.ingest.run import ingest, load_all, load_edges
from citebot.pack import build_from
from citebot.test_turkish import fixture_db

ROOT = Path(__file__).resolve().parents[1]
TOPICS = Path(__file__).resolve().parent / "topics.json"


class FakeJev:
    """Jev's HTTP endpoint: answers every question in a request. `score(question_key, spec)`
    gives a Noul probability; a Choice gets its options in order."""

    def __init__(self, score=lambda key, spec: 0.9) -> None:
        self.score = score
        self.calls: list[dict] = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode())
        self.calls.append(body)
        answers = {}
        for key, spec in body["questions"].items():
            if spec["type"] == "choice":
                options = [option for option in spec["criteria"] if option != "none"]
                answers[key] = {"probabilities": {option: 1.0 / (rank + 2) for rank, option in enumerate(options)}}
            else:
                answers[key] = {"noul": self.score(key, spec)}
        return _Response(json.dumps({"answers": answers}).encode())

    def articles_sent(self) -> list[int]:
        return [len(call["state"].get("articles", [])) for call in self.calls if "articles" in call["state"]]


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _Packs(unittest.TestCase):
    """A Turkish test pack (real rows from citebot/fixtures/tr), served in demo mode, with a
    private Jev cache."""

    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db = fixture_db(self.root / "lcg.db")
        with mock.patch.dict(os.environ, {"TR_DB": str(db)}):
            akn = self.root / "akn"
            ingest("tr-lcg", raw_root=self.root / "raw", akn_root=akn, allow_unchecked_licence=True)
        self.pack = self.root / "pack.db"
        build_from(load_all(akn), self.pack, edges=load_edges(akn), allow_unchecked=True, include_unsold=True)
        self.env = mock.patch.dict(os.environ, {
            "CITE_PACK": str(self.pack), "ONFILE_DEMO": "1", "EMBEDDING_PROVIDER": "none",
            "TYPESAFE_API_KEY": "test-key-not-real", "JEV_CACHE": str(self.root / "jev_cache.db"),
            "JEV_DAILY_CAP": "", "JEV_MAX_CANDIDATES": "", "X402_MODE": "demo",
        })
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def fake(self, fake: FakeJev):
        return mock.patch("citebot.jev.urllib.request.urlopen", side_effect=fake)


class RegistryTest(unittest.TestCase):
    def test_every_instrument_has_the_registry_fields(self) -> None:
        for item in jurisdictions.all_jurisdictions():
            for inst in item.instruments:
                self.assertIn(inst.mode, jurisdictions.MODES)
                self.assertTrue(inst.short_name and inst.aliases and inst.official_url and inst.scope, inst.native_id)
                self.assertIsInstance(inst.required, bool)
                self.assertGreater(inst.max_age_days, 0)
        self.assertEqual([j.code for j in jurisdictions.all_jurisdictions()], ["TR", "EU", "CH", "GB", "US", "AU", "CA", "LI", "DE", "AT", "NL", "EE"])

    def test_old_alias_names_still_work(self) -> None:
        from citebot import aliases

        self.assertEqual(aliases.EU["gdpr"], "32016R0679")
        self.assertEqual(aliases.EU["amla"], "32024R1620")
        self.assertEqual(aliases.CH["amla"], "955.0")
        self.assertEqual(aliases.CH_ARTICLES, {"220": {"973d", "973e", "973f", "973g", "973h", "973i"}})
        self.assertIn("235.1", aliases.CH_ACTS)
        self.assertEqual((aliases.SHORT["32016R0679"], aliases.SHORT["235.1"], aliases.SHORT["6698"]),
                         ("GDPR", "FADP/DSG", "KVKK"))

    def test_acts_for_jev_come_from_the_registry(self) -> None:
        from citebot.relevance import ACTS

        self.assertEqual(ACTS, jurisdictions.scopes())
        self.assertTrue(ACTS["235.1"].startswith("Swiss Federal Act on Data Protection"))
        self.assertIn("6698", ACTS)

    def test_generic_language_line_and_labels(self) -> None:
        self.assertEqual(jurisdictions.top_line("CH", "de"), "Swiss text in German (official language version)")
        self.assertEqual(jurisdictions.top_line("CH", "en"), "Swiss text in English (unofficial translation)")
        self.assertEqual(jurisdictions.top_line("EU", "en"), "EU text in English (official language version)")
        self.assertEqual(jurisdictions.top_line("TR", "tr"),
                         "Turkish text in Turkish (official language version). No English translation held.")
        self.assertEqual(jurisdictions.article_label("CH", "6"), "Art. 6")
        self.assertEqual(jurisdictions.article_label("EU", "17"), "Article 17")
        self.assertEqual(jurisdictions.article_label("TR", "35b"), "Madde 35/B")
        self.assertEqual(jurisdictions.default_language("EU"), "en")
        self.assertEqual(jurisdictions.default_language("CH"), "de")


class NoticeTest(unittest.TestCase):
    """Every reply carries its licence's notice and attribution, read from the pack."""

    def test_the_reply_footer_is_whatever_the_pack_recorded(self) -> None:
        from citebot.ingest import registry

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = json.loads(registry.LICENCES_PATH.read_text(encoding="utf-8"))
            for row in rows["licences"]:
                if row["id"] == "tr-mevzuat":
                    row["notice"] = "PACK-RECORDED NOTICE for this test."
            licences = root / "licences.json"
            licences.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            db = fixture_db(root / "lcg.db")
            with mock.patch.dict(os.environ, {"TR_DB": str(db)}), mock.patch.object(registry, "LICENCES_PATH", licences):
                ingest("tr-lcg", raw_root=root / "raw", akn_root=root / "akn", allow_unchecked_licence=True)
                build_from(load_all(root / "akn"), root / "pack.db", allow_unchecked=True, include_unsold=True)
            # licences.json is back to normal here; the pack keeps what it was built with.
            with mock.patch.dict(os.environ, {"CITE_PACK": str(root / "pack.db"), "ONFILE_DEMO": "1"}):
                from citebot.core import article_dict
                from citebot.lookup import cite
                from citebot.present import paid_card

                item = cite("KVKK 11")
                card = paid_card(item)
                shown = article_dict(item)
        self.assertIn("PACK-RECORDED NOTICE for this test.", card)
        self.assertTrue(shown["source_notice"].startswith("PACK-RECORDED NOTICE for this test."))
        self.assertIn("Hukuk ve Mevzuat Genel Müdürlüğü", shown["attribution"])

    def test_a_pack_without_licences_falls_back_to_the_registry_licence(self) -> None:
        from citebot.sources import source_notice

        with mock.patch.dict(os.environ, {"CITE_PACK": str(ROOT / "data" / "no-such-pack.db")}):
            self.assertIn("EUR-Lex", source_notice("EU"))
            self.assertIn("Bundeskanzlei", source_notice("CH"))
            self.assertIn("Source: Fedlex, Swiss Federal Chancellery.", source_notice("CH"))


class CountryFilterTest(_Packs):
    def test_detection_by_name_code_and_regulator(self) -> None:
        def codes(question: str) -> list[str]:
            return [country.code for country in jurisdictions.detect(question)]

        self.assertEqual(codes("can personal data be sent abroad in Singapore"), ["SG"])
        self.assertEqual(codes("what does the FCA require for crypto in the UK"), ["GB"])
        self.assertEqual(codes("Swiss rules on banking secrecy"), ["CH"])
        self.assertEqual(codes("KVKK and MASAK duties in Turkey"), ["TR"])
        # Short codes and regulators count only in capitals: ordinary words do not filter.
        self.assertEqual(codes("tell us about mas and uk-style rules for the sec"), [])

    def test_menu_questions_filter_only_where_they_name_a_country(self) -> None:
        topics = json.loads(TOPICS.read_text(encoding="utf-8"))["topics"]
        filtered = {
            question["text"]: [country.code for country in jurisdictions.detect(question["text"])]
            for topic in topics for question in topic["questions"]
            if question.get("kind") != "trip"  # trips go to the travel register, not law search
        }
        self.assertEqual({text: codes for text, codes in filtered.items() if codes},
                         {"who supervises AML in Switzerland": ["CH"]})

    def test_only_countries_not_held_yet_answer_free_with_no_button(self) -> None:
        from citebot import ask

        with mock.patch("citebot.ask.find") as find:
            reply = ask.on_search("who must report a suspicion", "uk,sg")
            named = ask.on_search("who must report a suspicion in Singapore")
            unknown = ask.on_search("who must report a suspicion", "xx")
        find.assert_not_called()
        self.assertEqual(reply.text, "United Kingdom and Singapore law is not held yet.")
        self.assertEqual(named.text, "Singapore law is not held yet.")
        self.assertEqual(unknown.text, "XX law is not held yet.")
        for outgoing in (reply, named, unknown):
            self.assertIsNone(outgoing.keyboard)
            self.assertIsNone(outgoing.invoice)
            self.assertIsNone(outgoing.pending)

    def test_a_mixed_filter_searches_the_held_country_and_names_the_other(self) -> None:
        from citebot import ask

        with self.fake(FakeJev()) as http:
            reply = ask.on_search("can personal data be sent abroad", "uk,tr")
        self.assertTrue(reply.text.startswith("United Kingdom law is not held yet."))
        self.assertIn("KVKK", reply.text)
        sent = [article["act"] for call in http.side_effect.calls for article in call["state"].get("articles", [])]
        self.assertTrue(sent and all("Turkish" in act or "KVKK" in act or "Payments Law" in act for act in sent), sent)

    def test_a_registry_country_the_pack_does_not_offer_is_not_held_yet(self) -> None:
        from citebot import ask
        from citebot.core import offered_jurisdictions

        # Outside demo mode the Turkish test pack is not sold, so Türkiye is not offered.
        with mock.patch.dict(os.environ, {"ONFILE_DEMO": ""}), mock.patch("citebot.ask.find") as find:
            self.assertEqual(offered_jurisdictions(), set())
            reply = ask.on_search("who must report a suspicion", "tr")
            named = ask.on_search("who must report a suspicion in Turkey")
        find.assert_not_called()
        self.assertEqual((reply.text, named.text), ("Türkiye law is not held yet.", "Türkiye law is not held yet."))
        self.assertIsNone(reply.keyboard)
        # A pack with no Turkish text at all says the same.
        with TemporaryDirectory() as tmp:
            sample = Path(tmp) / "akn"
            ingest("sample", fetch=True, raw_root=Path(tmp) / "raw", akn_root=sample)
            build_from(load_all(sample), Path(tmp) / "pack.db", include_unsold=True)
            with mock.patch.dict(os.environ, {"CITE_PACK": str(Path(tmp) / "pack.db")}), \
                    mock.patch("citebot.ask.find") as find:
                self.assertNotIn("TR", offered_jurisdictions())
                self.assertEqual(ask.on_search("who must report", "tr").text, "Türkiye law is not held yet.")
            find.assert_not_called()
        # In demo mode the same Turkish pack is offered and searched.
        self.assertEqual(offered_jurisdictions(), {"TR"})

    def test_bot_in_command_routes_to_the_filtered_search(self) -> None:
        from citebot import bot

        sent = []
        with mock.patch.object(bot, "_send", side_effect=lambda token, chat, text, *a, **k: sent.append(text)), \
                mock.patch.object(bot, "on_search", wraps=bot.on_search) as on_search:
            bot._handle("t", {"message": {"chat": {"id": 1}, "text": "/in uk,sg who must report a suspicion"}})
        on_search.assert_called_once_with("who must report a suspicion", "uk,sg")
        self.assertEqual(sent, ["United Kingdom and Singapore law is not held yet."])

    def test_api_and_mcp_take_a_jurisdictions_list_and_charge_nothing_for_not_held(self) -> None:
        from fastapi.testclient import TestClient

        from citebot import billing
        from citebot.api import create_app
        from citebot.mcp_server import handle_message

        with mock.patch.dict(os.environ, {"BILLING_DB": str(self.root / "billing.db")}):
            _key, token = billing.create_key("t")
            before = billing.lookup_token(token)
            client = TestClient(create_app())
            answer = client.get("/v1/search", params={"q": "who must report", "jurisdictions": "uk,sg"},
                                headers={"X-API-Key": token})
            body = answer.json()
            mcp = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "search", "arguments": {"query": "who must report", "jurisdictions": ["sg"]}}},
                token=token, resource_url="mcp://test")
            after = billing.lookup_token(token)
        self.assertEqual(answer.status_code, 200, body)
        self.assertEqual((body["held"], body["not_held_yet"], body["note"]),
                         (False, ["GB", "SG"], "United Kingdom and Singapore law is not held yet."))
        public = json.loads(mcp["result"]["content"][0]["text"])
        self.assertEqual((public["held"], public["not_held_yet"]), (False, ["SG"]))
        self.assertEqual(after.balance_micro, 0)
        self.assertEqual(after.free_remaining, before.free_remaining, "a not-held search is free")


class JevCostTest(_Packs):
    def test_at_most_jev_max_candidates_articles_go_to_jev(self) -> None:
        from citebot.core import search_answering
        from citebot.match import _rows
        from citebot.pack import connect
        from citebot.relevance import keyword_candidates

        question = "kişisel verilerin işlenmesi ilgili kişi"
        con = connect()
        try:
            self.assertGreaterEqual(len(keyword_candidates(question, _rows(con), 8)), 2, "the query matches several")
        finally:
            con.close()
        with mock.patch.dict(os.environ, {"JEV_MAX_CANDIDATES": "1"}), self.fake(FakeJev()) as http:
            search_answering(question)
        self.assertTrue(http.side_effect.articles_sent())
        self.assertEqual(max(http.side_effect.articles_sent()), 1)

    def test_keyword_candidates_take_turns_across_jurisdictions_up_to_the_cap(self) -> None:
        from citebot.relevance import keyword_candidates

        # Ten articles per jurisdiction; two of each are about widget licences.
        filler = ("harbour dues", "tax returns", "road signs", "fishing quotas", "school meals", "bus lanes")
        rows = [(code, f"{code}-act", f"{code} act", str(n),
                 "Widget licence" if n <= 2 else filler[n % len(filler)].title(),
                 (f"A widget licence is needed for widgets of class {n}." if n <= 2 else f"Rules on {filler[n % len(filler)]}."),
                 "", "", "en", "") for code in ("EU", "CH") for n in range(1, 11)]
        with mock.patch.dict(os.environ, {"EMBEDDING_PROVIDER": "none"}):
            picked = keyword_candidates("widget licence", rows, 3)
        self.assertEqual(len(picked), 3)
        self.assertEqual([item.jurisdiction for item in picked], ["CH", "EU", "CH"])

    def test_a_second_identical_question_makes_no_jev_call(self) -> None:
        from citebot.core import search_answering

        fake = FakeJev()
        with self.fake(fake):
            first = search_answering("Can personal data be sent abroad?")
            calls = len(fake.calls)
            second = search_answering("can personal data  be sent abroad")
        self.assertTrue(first)
        self.assertGreater(calls, 0)
        self.assertEqual(len(fake.calls), calls, "the repeat was answered from data/jev_cache.db")
        self.assertEqual([(i.instrument_id, i.article) for i in first], [(i.instrument_id, i.article) for i in second])
        day = jev.usage(1)[0]
        self.assertEqual(day[1], calls)
        self.assertGreater(day[2], 0, "cache hits are counted")

    def test_the_cache_stores_hashes_and_scores_never_the_question(self) -> None:
        from citebot.core import search_answering

        with self.fake(FakeJev()):
            search_answering("a very particular question about data sent abroad")
        con = sqlite3.connect(self.root / "jev_cache.db")
        try:
            dump = "\n".join(str(row) for row in con.execute("select * from answers"))
        finally:
            con.close()
        self.assertTrue(dump)
        self.assertNotIn("particular", dump)

    def test_the_daily_cap_fails_closed_like_jev_down(self) -> None:
        from citebot import ask
        from citebot.core import search_answering
        from citebot.relevance import find
        from citebot.pack import connect

        fake = FakeJev()
        with mock.patch.dict(os.environ, {"JEV_DAILY_CAP": "1"}), self.fake(fake):
            search_answering("first question about personal data abroad")
            used = len(fake.calls)
            con = connect()
            try:
                capped = find(con, "another question about money laundering reports")
            finally:
                con.close()
            reply = ask.on_search("a third question about bank secrecy")
        self.assertEqual(used, 1)
        self.assertIsNone(capped, "over the cap is None, the same as Jev down")
        self.assertEqual(len(fake.calls), 1, "no call is sent over the cap")
        self.assertTrue(reply.text.startswith("No article held answers this"))
        self.assertIsNone(reply.keyboard)
        self.assertIsNone(reply.invoice)
        self.assertGreater(jev.usage(1)[0][3], 0, "refusals at the cap are counted")

    def test_trip_jev_calls_are_counted_and_stop_at_the_cap(self) -> None:
        from citebot import travel_door

        if not travel_door.register_available():
            self.skipTest("the private travel register is not available")

        _places, lookup = travel_door._travel_modules()
        import jev_match

        seen: list[bool] = []
        real = lookup.lookup

        def spy(query, trip, on_date, con, use_jev=True):
            seen.append(use_jev)
            return real(query, trip, on_date, con, use_jev=False)

        with mock.patch.dict(os.environ, {"JEV_DAILY_CAP": "0"}), \
                mock.patch.object(jev_match, "_call_jev") as call, \
                mock.patch.object(lookup, "lookup", side_effect=spy):
            routed = travel_door.trip_probability("can I bring cheese from Switzerland to Italy")
            travel_door.answer("cheese from CH to IT by road")
        call.assert_not_called()
        self.assertIsNone(routed, "over the cap the message stays with law search")
        self.assertEqual(seen, [False], "the register's matcher runs on keywords alone")
        self.assertGreaterEqual(jev.usage(1)[0][3], 2, "each refusal is counted")

    def test_full_text_ends_with_the_licence_notice(self) -> None:
        from dataclasses import replace

        from citebot.lookup import cite
        from citebot.present import full_text_chunks
        from citebot.sources import source_notice

        item = cite("KVKK 11")
        notice = source_notice("TR", "6698")
        self.assertTrue(full_text_chunks(item)[-1].endswith(f"<i>{notice}</i>"))
        chunks = full_text_chunks(replace(item, text="MADDE 1- " + "çok uzun metin\n" * 600))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 4096 for chunk in chunks))
        self.assertIn(notice, chunks[-1])

    def test_fallback_runs_only_when_the_keyword_candidates_answer_nothing(self) -> None:
        from citebot.core import search_answering

        answered = FakeJev()
        with self.fake(answered):
            search_answering("kişisel verilerin yurt dışına aktarılması")
        self.assertEqual(len(answered.calls), 1, "keyword candidates answered: one call")

        def no_for_keywords(key, spec):
            # Say no to the first article step, yes to the act step and the fallback's articles.
            return 0.9 if key.startswith("act") or len(nothing.calls) > 1 else 0.1

        nothing = FakeJev(no_for_keywords)
        with self.fake(nothing):
            found = search_answering("a question the keywords miss about personal data abroad")
        kinds = [next(iter(call["questions"].values()))["type"] for call in nothing.calls]
        self.assertEqual(kinds[0], "noul")
        self.assertIn("choice", kinds, "the three-step fallback ran")
        self.assertTrue(found)


class LinkOnlyTest(_Packs):
    """A link-only instrument (fixture entry; none is marked link-only in the real registry)."""

    def setUp(self) -> None:
        super().setUp()
        registry_dir = self.root / "registry"
        shutil.copytree(jurisdictions.REGISTRY, registry_dir)
        ch = json.loads((registry_dir / "ch.json").read_text(encoding="utf-8"))
        ch["instruments"].append({
            "native_id": "999.9", "short_name": "TESTLINK", "aliases": ["testlink"], "mode": "link_only",
            "official_url": "https://example.invalid/testlink", "required": False, "max_age_days": 400,
            "scope": "Test link-only act: widget licensing", "title_en": "Test Widget Act",
        })
        (registry_dir / "ch.json").write_text(json.dumps(ch, ensure_ascii=False), encoding="utf-8")
        self.registry = mock.patch.object(jurisdictions, "REGISTRY", registry_dir)
        self.registry.start()
        jurisdictions.reload()

    def tearDown(self) -> None:
        self.registry.stop()
        jurisdictions.reload()
        super().tearDown()

    def test_real_registry_marks_nothing_link_only(self) -> None:
        self.registry.stop()
        jurisdictions.reload()
        try:
            self.assertEqual([i.native_id for i in jurisdictions.instruments() if i.link_only], [])
        finally:
            self.registry.start()
            jurisdictions.reload()

    def test_cite_gives_a_free_card_with_the_link_and_no_invoice(self) -> None:
        from citebot import ask
        from citebot.core import article_dict, price_kind_cite
        from citebot.lookup import cite, render_named

        item = cite("testlink 5")
        self.assertTrue(item.link_only)
        reply = ask.on_unlock("999.9", "5")
        self.assertIsNone(reply.invoice)
        self.assertIn("Text not held (publisher's terms)", reply.text)
        self.assertIn('href="https://example.invalid/testlink"', reply.text)
        self.assertIsNone(price_kind_cite(item))
        self.assertEqual(article_dict(item)["note"], "Text not held (publisher's terms)")
        self.assertNotIn("text", article_dict(item))
        self.assertIn("Text not held (publisher's terms)", render_named(item))

    def test_api_cite_of_a_link_only_instrument_is_free(self) -> None:
        from fastapi.testclient import TestClient

        from citebot import billing
        from citebot.api import create_app

        with mock.patch.dict(os.environ, {"BILLING_DB": str(self.root / "billing.db")}):
            _key, token = billing.create_key("t")
            before = billing.lookup_token(token).free_remaining
            answer = TestClient(create_app()).get("/v1/cite", params={"instrument": "testlink", "article": "5"},
                                                  headers={"X-API-Key": token})
            after = billing.lookup_token(token).free_remaining
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertTrue(answer.json()["article"]["link_only"])
        self.assertEqual(before, after, "no free-tier call used")

    def test_bot_cite_of_a_link_only_instrument_sends_the_free_card_and_no_invoice(self) -> None:
        from citebot import bot

        sent = []
        with mock.patch.object(bot, "_invoice") as invoice, \
                mock.patch.object(bot, "_send", side_effect=lambda token, chat, text, *a, **k: sent.append(text)):
            bot._handle("t", {"message": {"chat": {"id": 1}, "text": "/cite testlink 5"}})
        invoice.assert_not_called()
        self.assertEqual(len(sent), 1)
        self.assertIn("Text not held (publisher's terms)", sent[0])

    def test_search_that_picks_the_link_only_act_shows_the_free_card_without_an_unlock_button(self) -> None:
        from citebot import ask

        def only_the_link_act(key, spec):
            return 0.9 if "widget" in spec.get("instructions", "") else 0.05

        with self.fake(FakeJev(only_the_link_act)):
            reply = ask.on_search("who needs a widget licence", "ch")
        self.assertIn("Text not held (publisher's terms)", reply.text)
        self.assertIsNone(reply.keyboard)
        self.assertIsNone(reply.invoice)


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
