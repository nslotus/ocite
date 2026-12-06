"""Concepts: the migrated crosswalk, who may be shown, suggest and review. No network."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import concepts
from citebot.crosswalk import equivalent_for
from citebot.match import Named

ROOT = Path(__file__).resolve().parents[1]
OLD_CROSSWALK = Path(__file__).resolve().parent / "fixtures" / "crosswalk_v1.json"
ASKED_FOR = (
    "vasp-licensing", "crypto-asset-definition", "stablecoin-issuance", "stablecoin-reserves", "travel-rule", "cdd-kyc",
    "enhanced-due-diligence", "beneficial-ownership", "suspicious-activity-reporting", "aml-record-keeping",
    "sanctions-screening", "payment-institution-licensing", "e-money-issuance", "strong-customer-authentication",
    "safeguarding-client-funds", "market-abuse-insider-dealing", "prospectus-whitepaper", "investor-classification",
    "ict-third-party-outsourcing", "ict-incident-reporting", "data-subject-access", "right-to-erasure",
    "data-breach-notification", "cross-border-data-transfer", "dpo-requirement", "ai-risk-classification",
    "ai-transparency",
)
GDPR = "/akn/eu/act/regulation/2016/679"
FADP = "/akn/ch/act/2020-09-25/235.1"


def _old_lookup(pairs: list[dict], jurisdiction: str, instrument: str, article: str) -> set[tuple]:
    """What crosswalk.lookup_pairs returned before the migration: the pairs for this exact
    article if any, else the ones for its whole act. As (other jurisdiction, instrument,
    article, status, note)."""
    side, other = ("eu", "ch") if jurisdiction == "EU" else ("ch", "eu")
    matched = [pair for pair in pairs if pair[f"{side}_instrument"] == instrument]
    specific = [pair for pair in matched if pair[f"{side}_article"] and pair[f"{side}_article"] == article]
    chosen = specific or [pair for pair in matched if not pair[f"{side}_article"]]
    return {(other.upper(), pair[f"{other}_instrument"], pair[f"{other}_article"], pair["status"], pair["note"])
            for pair in chosen}


def _new_lookup(jurisdiction: str, instrument: str, article: str) -> set[tuple]:
    return {(link.target.jurisdiction, link.target.native_id, link.target.article, link.status, link.note)
            for link in concepts.links(None, jurisdiction, instrument, article)}


def _member(concept: str, work_uri: str, eid: str, status: str = "unverified", **extra) -> dict:
    row = {"concept_id": concept, "work_uri": work_uri, "eid": eid, "role": "requires",
           "confidence": 1.0 if status == "verified" else 0.6, "status": status, "method": "human",
           "verified_by": "test" if status == "verified" else "", "verified_on": "", "note": "Test member."}
    row.update(extra)
    return row


def _pack(path: Path) -> None:
    """A v1 articles table with a works table, enough for suggest and equivalent_for."""
    con = sqlite3.connect(path)
    con.execute(
        "create table articles (jurisdiction text, instrument_id text, title text, article text, heading text, "
        "text text, text_date text, url text, consolidated integer, language text, eli text)"
    )
    con.execute("create table works (work_uri text, jurisdiction text, native_id text)")
    rows = [
        ("EU", "32016R0679", "Regulation (EU) 2016/679", "17", "Right to erasure",
         "The data subject shall have the right to obtain the erasure of personal data without undue delay.", "en"),
        ("EU", "32016R0679", "Regulation (EU) 2016/679", "5", "Principles relating to processing",
         "Personal data shall be kept no longer than is necessary and erased or rectified without delay.", "en"),
        ("CH", "235.1", "Bundesgesetz über den Datenschutz", "6", "Grundsätze",
         "Personendaten werden vernichtet oder anonymisiert und unrichtige Daten werden gelöscht.", "de"),
        ("CH", "235.1", "Bundesgesetz über den Datenschutz", "32", "Rechtsansprüche",
         "Personendaten können gelöscht oder vernichtet werden.", "de"),
    ]
    # Unrelated articles, so BM25 has a corpus to weigh words against.
    filler = ["payment accounts and fees", "the capital of credit institutions", "trading venues and order books",
              "the white paper of a token offer", "outsourcing to cloud providers", "reports of ICT incidents",
              "market manipulation by traders", "the licence of an exchange", "client classification rules",
              "frozen assets of listed persons"]
    rows += [("EU", "32099R0001", "Filler Regulation", str(100 + index), topic.capitalize(),
              f"This article lays down rules on {topic}.", "en") for index, topic in enumerate(filler)]
    con.executemany(
        "insert into articles values (?, ?, ?, ?, ?, ?, '2024-01-01', '', 1, ?, '')", rows,
    )
    con.executemany("insert into works values (?, ?, ?)", [(GDPR, "eu", "32016R0679"), (FADP, "ch", "235.1"),
                                                           ("/akn/eu/act/regulation/2099/1", "eu", "32099R0001")])
    con.commit()
    con.close()



# These tests pin the EU/CH/TR members reviewed before the UK and US were filed (2026-12-06).
_LEGACY = Path(__file__).resolve().parent / "fixtures" / "concept_members_v1.json"
_REAL_MEMBERS = None


def setUpModule() -> None:
    global _REAL_MEMBERS
    from citebot import concepts as _c

    _REAL_MEMBERS = _c.MEMBERS_PATH
    _c.MEMBERS_PATH = _LEGACY
    os.environ["CONCEPT_MEMBERS"] = str(_LEGACY)


def tearDownModule() -> None:
    from citebot import concepts as _c

    _c.MEMBERS_PATH = _REAL_MEMBERS
    os.environ.pop("CONCEPT_MEMBERS", None)

class ConceptFilesTest(unittest.TestCase):
    def test_every_asked_for_concept_is_there_with_one_neutral_sentence(self) -> None:
        found = concepts.load_concepts()
        for ident in ASKED_FOR:
            self.assertIn(ident, found)
        for concept in found.values():
            self.assertTrue(concept.definition.endswith("."), concept.id)
            self.assertNotIn(". ", concept.definition, concept.id)
            self.assertGreaterEqual(len(concept.example_questions), 1, concept.id)
            for word in ("equivalent", "stricter", "compliant", "legal", "illegal", "allowed"):
                self.assertNotIn(word, concept.definition.lower(), concept.id)
            if concept.parent:
                self.assertIn(concept.parent, found)

    def test_members_file_validates_and_keeps_the_migrated_status(self) -> None:
        members = concepts.load_members(concepts.MEMBERS_PATH)
        self.assertTrue(all(member.method == "migrated" for member in members))
        verified = {(m.concept_id, m.work_uri, m.eid) for m in members if m.status == "verified"}
        self.assertIn(("right-to-erasure", FADP, "art_6"), verified)
        self.assertIn(("right-to-erasure", FADP, "art_32"), verified)
        self.assertIn(("right-to-erasure", GDPR, "art_17"), verified)
        self.assertNotIn(("suspicious-activity-reporting", "/akn/ch/act/1997-10-10/955.0", "art_9"), verified)
        # Migrated rows name the file they were checked in, never a reviewer who did not review them.
        self.assertFalse(any(m.verified_by == concepts.REVIEWER for m in members if m.method == "migrated"))

    def test_a_bad_member_is_refused(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "members.json"
            for bad in ({"role": "satisfies"}, {"status": "equivalent"}, {"confidence": 1.5}, {"note": ""},
                        {"concept_id": "no-such-topic"}):
                path.write_text(json.dumps({"members": [_member("right-to-erasure", GDPR, "art_17", **bad)]}),
                                encoding="utf-8")
                with self.assertRaises(ValueError):
                    concepts.load_members(path)
            path.write_text(json.dumps({"members": [_member("right-to-erasure", GDPR, "art_17", status="verified",
                                                            verified_by="")]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                concepts.load_members(path)

    def test_native_ids_from_work_uris(self) -> None:
        self.assertEqual(concepts.native_id(GDPR), "32016R0679")
        self.assertEqual(concepts.native_id("/akn/eu/act/directive/2015/849"), "32015L0849")
        self.assertEqual(concepts.native_id(FADP), "235.1")
        self.assertEqual(concepts.native_id("/akn/gb/act/ukpga/2000/8"), "8")


# Owner's review on 2026-11-26, after the migration: these crosswalk pairs are not on the same
# topic any more (MiCA left dlt-market-infrastructure; CO Art. 973d left crypto-asset-definition;
# GwG left payment-institution-licensing).
DROPPED = {
    ("32015L2366", "", "955.0", ""),  # PSD2 - GwG
    ("32023R1114", "", "958.1", ""),  # MiCA - FMIA
    ("32023R1114", "", "220", "973d"),  # MiCA - CO 973d
}
# No person checked this pair; unverified until the owner reviews it.
UNVERIFIED = {("32015L0849", "33", "955.0", "9")}


def _pair_key(pair: dict) -> tuple[str, str, str, str]:
    return pair["eu_instrument"], pair["eu_article"], pair["ch_instrument"], pair["ch_article"]


def _expected_pairs() -> list[dict]:
    """The 19 old pairs with the owner's changes applied, plus the one pair they created
    (CO Art. 973d filed with the DLT Pilot Regime)."""
    pairs = json.loads(OLD_CROSSWALK.read_text(encoding="utf-8"))["pairs"]
    out = []
    for pair in pairs:
        if _pair_key(pair) in DROPPED:
            continue
        if _pair_key(pair) in UNVERIFIED:
            pair = {**pair, "status": "unverified"}
        out.append(pair)
    co = next(m for m in concepts.load_members(concepts.MEMBERS_PATH)
              if m.concept_id == "dlt-market-infrastructure" and m.eid == "art_973d")
    out.append({"eu_instrument": "32022R0858", "eu_article": "", "ch_instrument": "220", "ch_article": "973d",
                "status": "unverified", "note": co.note})
    return out


class ParityTest(unittest.TestCase):
    """Every lookup the crosswalk pairs answered is answered the same way by the concepts (the
    same other articles, status and note, both directions), except for the owner's changes."""

    def test_old_pairs_and_concepts_give_the_same_answers_apart_from_the_reviewed_changes(self) -> None:
        old = json.loads(OLD_CROSSWALK.read_text(encoding="utf-8"))["pairs"]
        self.assertEqual(len(old), 19)
        self.assertEqual(len(DROPPED & {_pair_key(pair) for pair in old}), 3)
        pairs = _expected_pairs()
        self.assertEqual(len(pairs), 17)
        probes = set()
        for pair in pairs:
            for side in ("eu", "ch"):
                instrument = pair[f"{side}_instrument"]
                probes.add((side.upper(), instrument, pair[f"{side}_article"] or "1"))
                # An article with no pair of its own falls back to the whole act.
                probes.add((side.upper(), instrument, "9999"))
        for probe in sorted(probes):
            with self.subTest(probe=probe):
                self.assertEqual(_new_lookup(*probe), _old_lookup(pairs, *probe))

    def test_the_dropped_pairs_are_gone_and_amld_33_is_unverified(self) -> None:
        self.assertNotIn("32015L2366", {l.target.native_id for l in concepts.links(None, "CH", "955.0", "1")})
        self.assertNotIn("955.0", {l.target.native_id for l in concepts.links(None, "EU", "32015L2366", "1")})
        self.assertEqual({l.target.native_id for l in concepts.links(None, "EU", "32023R1114", "1")}, {"954.1", "952.0"})
        self.assertEqual({l.target.native_id for l in concepts.links(None, "CH", "220", "973d")}, {"32022R0858"})
        self.assertEqual([l.status for l in concepts.links(None, "EU", "32015L0849", "33")], ["unverified"])

    def test_a_pair_both_of_whose_members_are_verified_is_the_only_verified_link(self) -> None:
        links = concepts.links(None, "CH", "235.1", "6")
        self.assertEqual([(l.target.native_id, l.target.article, l.status) for l in links],
                         [("32016R0679", "17", "verified")])


class ShownTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "members.json"
        shutil.copy(concepts.MEMBERS_PATH, self.path)
        self._saved = os.environ.get("CONCEPT_MEMBERS")
        os.environ["CONCEPT_MEMBERS"] = str(self.path)

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop("CONCEPT_MEMBERS", None)
        else:
            os.environ["CONCEPT_MEMBERS"] = self._saved
        self.tmp.cleanup()

    def _add(self, *rows: dict) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw["members"].extend(rows)
        self.path.write_text(json.dumps(raw), encoding="utf-8")

    def test_turkish_and_unknown_members_are_stored_but_never_shown_or_offered(self) -> None:
        self._add(_member("right-to-erasure", "/akn/tr/act/2016-03-24/6698", "art_7"),
                  _member("right-to-erasure", "/akn/xx/act/2020/1", "art_1"))
        self.assertEqual(len(concepts.load_members()), 32)
        self.assertEqual({link.target.jurisdiction for link in concepts.links(None, "EU", "32016R0679", "17")}, {"CH"})
        self.assertEqual(concepts.elsewhere("EU", "32016R0679", "17"), ["CH"])
        # From the Turkish side nothing is offered either.
        self.assertEqual(concepts.links(None, "TR", "6698", "7"), [])
        self.assertFalse(concepts.shown("TR"))
        self.assertFalse(concepts.shown("XX"))

    def test_unsold_work_in_a_v2_pack_is_hidden_even_where_the_registry_would_show_it(self) -> None:
        con = sqlite3.connect(":memory:")
        con.execute("create table licences (id text, commercial_ok integer)")
        con.execute("create table expressions (work_uri text, licence_id text)")
        con.execute("insert into licences values ('closed', 0)")
        con.execute("insert into expressions values (?, 'closed')", (FADP,))
        self.assertEqual(concepts.links(con, "EU", "32016R0679", "17"), [])

    def test_other_jurisdictions_verified_first_and_unverified_say_so(self) -> None:
        self._add(_member("right-to-erasure", "/akn/gb/act/ukpga/2018/12", "sec_47"),
                  _member("right-to-erasure", "/akn/sg/act/2012/26", "sec_25", status="verified"))
        visible = {"EU", "CH", "GB", "SG"}
        with mock.patch.object(concepts, "shown", side_effect=lambda code: code in visible):
            self.assertEqual(concepts.elsewhere("EU", "32016R0679", "17"), ["CH", "SG", "UK"])
            with TemporaryDirectory() as tmp:
                _pack(Path(tmp) / "pack.db")
                con = sqlite3.connect(Path(tmp) / "pack.db")
                try:
                    item = Named("EU", "32016R0679", "Regulation (EU) 2016/679", "17", "Right to erasure", "", "", "", 0)
                    found = equivalent_for(con, item)
                finally:
                    con.close()
        lines = found.text.splitlines()
        self.assertEqual(lines[0], "Same topic elsewhere: CH · SG · UK")
        body = lines[4:]
        self.assertEqual([line.split(" Test member.")[0].split(". Checked")[0] for line in body], [
            "FADP (SR 235.1) Art. 6 — verified",
            "FADP (SR 235.1) Art. 32 — verified",
            "26 (26) Section 25 — verified.",
            "12 (12) Section 47 (unverified match).",
        ])
        self.assertEqual([(hit.jurisdiction, hit.article) for hit in found.hits], [("CH", "6"), ("CH", "32")])
        for word in ("equivalent", "stricter", "satisf"):
            self.assertNotIn(word, found.text.lower())


class WorksTableTest(unittest.TestCase):
    setUp = ShownTest.setUp
    tearDown = ShownTest.tearDown
    _add = ShownTest._add

    def test_a_member_resolves_through_the_packs_works_table(self) -> None:
        """A UK act cited as 'DPA 2018' whose URI ends in '12': the pack's works table, not the
        URI, says which held article the member is."""
        uri = "/akn/gb/act/ukpga/2018/12"
        self._add(_member("right-to-erasure", uri, "art_47", status="verified"))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack.db"
            _pack(path)
            con = sqlite3.connect(path)
            con.execute("insert into works values (?, 'gb', 'DPA 2018')", (uri,))
            con.execute("insert into articles values ('GB', 'DPA 2018', 'Data Protection Act 2018', '47', "
                        "'Right to erasure or restriction', 'The controller must erase personal data.', "
                        "'2024-01-01', '', 1, 'en', '')")
            con.commit()
            try:
                with mock.patch.object(concepts, "shown", side_effect=lambda code: code in {"EU", "CH", "GB"}):
                    self.assertEqual(concepts.links(None, "GB", "DPA 2018", "47"), [])
                    from_uk = concepts.links(con, "GB", "DPA 2018", "47")
                    item = Named("EU", "32016R0679", "Regulation (EU) 2016/679", "17", "Right to erasure", "", "", "", 0)
                    found = equivalent_for(con, item)
                    self.assertEqual(concepts.elsewhere("EU", "32016R0679", "17", con), ["CH", "UK"])
            finally:
                con.close()
        self.assertEqual({(l.target.native_id, l.target.article) for l in from_uk},
                         {("32016R0679", "17"), ("235.1", "6"), ("235.1", "32")})
        self.assertIn(("GB", "DPA 2018", "47"), {(h.jurisdiction, h.instrument_id, h.article) for h in found.hits})
        # The resolved id is never written back to the reviewed file.
        self.assertNotIn('"native"', self.path.read_text(encoding="utf-8"))


class SuggestReviewTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "members.json"
        shutil.copy(concepts.MEMBERS_PATH, self.path)
        _pack(self.root / "pack.db")
        self._saved = {name: os.environ.get(name) for name in ("EMBEDDING_PROVIDER", "TYPESAFE_API_KEY", "ONFILE_DEMO")}
        os.environ["EMBEDDING_PROVIDER"] = "none"
        os.environ.pop("ONFILE_DEMO", None)

    def tearDown(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def _suggest(self, scored=None, jurisdiction=None):
        def fake(question, candidates):
            self.assertIn("Erasure of personal data", question)
            return [(item, 0.81) for item in candidates if item.article == "5"] if scored is None else scored

        con = sqlite3.connect(self.root / "pack.db")
        try:
            with mock.patch("citebot.jev.enabled", return_value=True), \
                    mock.patch("citebot.relevance.answering", side_effect=fake):
                return concepts.suggest("right-to-erasure", con, jurisdiction=jurisdiction, path=self.path)
        finally:
            con.close()

    def test_suggest_creates_only_unverified_rows_and_leaves_verified_ones_alone(self) -> None:
        before = {m.key: m for m in concepts.load_members(self.path)}
        added, message = self._suggest()
        self.assertEqual([m.key for m in added], [f"right-to-erasure|{GDPR}|art_5"])
        self.assertIn("1 unverified", message)
        after = {m.key: m for m in concepts.load_members(self.path)}
        new = [after[key] for key in after if key not in before]
        self.assertEqual(len(new), 1)
        for member in new:
            self.assertEqual((member.status, member.method, member.verified_by, member.verified_on),
                             ("unverified", "jev", "", ""))
            self.assertEqual(member.confidence, 0.81)
        for key, member in before.items():
            self.assertEqual(after[key], member)
        # Run again: what is already filed is not proposed a second time.
        added, _message = self._suggest()
        self.assertEqual(added, [])

    def test_without_jev_nothing_is_suggested(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        con = sqlite3.connect(self.root / "pack.db")
        try:
            with mock.patch("citebot.jev.enabled", return_value=False):
                added, message = concepts.suggest("right-to-erasure", con, path=self.path)
        finally:
            con.close()
        self.assertEqual(added, [])
        self.assertIn("nothing was suggested", message)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_jurisdiction_not_held_and_unknown_concept_say_so(self) -> None:
        added, message = self._suggest(jurisdiction="gb")
        self.assertEqual(added, [])
        self.assertIn("No held article for UK", message)
        con = sqlite3.connect(self.root / "pack.db")
        try:
            self.assertIn("Unknown concept", concepts.suggest("no-such", con, path=self.path)[1])
        finally:
            con.close()

    def test_accept_marks_the_reviewer_and_date_and_reject_is_remembered(self) -> None:
        self._suggest()
        key = f"right-to-erasure|{GDPR}|art_5"
        done = concepts.accept([key], path=self.path, today=date(2026, 11, 26))
        self.assertEqual([(m.status, m.verified_by, m.verified_on) for m in done],
                         [("verified", "blockchain-lugano", "2026-11-26")])
        self.assertNotIn(key, {m.key for m in concepts.unverified(self.path)})
        other = concepts.unverified(self.path)[0]
        gone = concepts.reject([other.key], path=self.path, today=date(2026, 11, 26))
        self.assertEqual([m.key for m in gone], [other.key])
        self.assertNotIn(other.key, {m.key for m in concepts.load_members(self.path)})
        self.assertIn(other.key, {row["key"] for row in concepts.load_rejected(self.path)})
        # A verified member cannot be rejected by mistake.
        self.assertEqual(concepts.reject([key], path=self.path), [])

    def test_a_rejected_suggestion_is_not_proposed_again(self) -> None:
        self._suggest()
        key = f"right-to-erasure|{GDPR}|art_5"
        concepts.reject([key], path=self.path)
        added, _message = self._suggest()
        self.assertEqual(added, [])

    def test_review_cli_lists_and_accepts_by_number_without_a_terminal(self) -> None:
        env = {**os.environ, "CONCEPT_MEMBERS": str(self.path), "TYPESAFE_API_KEY": "", "PYTHONIOENCODING": "utf-8"}
        listed = subprocess.run([sys.executable, "-m", "citebot", "concepts", "review"], cwd=ROOT, env=env,
                                capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("1. beneficial-ownership|", listed.stdout)
        self.assertIn("--accept N", listed.stdout)
        first = concepts.unverified(self.path)[0]
        accepted = subprocess.run([sys.executable, "-m", "citebot", "concepts", "review", "--accept", "1"],
                                  cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertIn("Accepted 1, rejected 0.", accepted.stdout)
        row = next(m for m in concepts.load_members(self.path) if m.key == first.key)
        self.assertEqual((row.status, row.verified_by), ("verified", "blockchain-lugano"))

    def test_suggest_cli_without_a_jev_key_saves_nothing(self) -> None:
        before = self.path.read_text(encoding="utf-8")
        env = {**os.environ, "CONCEPT_MEMBERS": str(self.path), "TYPESAFE_API_KEY": "", "PYTHONIOENCODING": "utf-8"}
        run = subprocess.run([sys.executable, "-m", "citebot", "concepts", "suggest", "right-to-erasure",
                              "--pack", str(self.root / "pack.db")], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("nothing was suggested", run.stdout)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)


class PackTablesTest(unittest.TestCase):
    def test_write_tables_has_the_spec_columns_and_every_member(self) -> None:
        con = sqlite3.connect(":memory:")
        count = concepts.write_tables(con)
        self.assertEqual(count, len(concepts.load_members(concepts.MEMBERS_PATH)))
        columns = [row[1] for row in con.execute("pragma table_info(concept_members)")]
        self.assertEqual(columns, ["concept_id", "work_uri", "eid", "role", "confidence", "status", "method",
                                   "verified_by", "verified_on", "note"])
        self.assertEqual([row[1] for row in con.execute("pragma table_info(concepts)")],
                         ["concept_id", "label", "parent", "definition", "example_questions"])
        rows = con.execute(
            "select eid, status from concept_members where concept_id = 'right-to-erasure' order by eid"
        ).fetchall()
        self.assertEqual(rows, [("art_17", "verified"), ("art_32", "verified"), ("art_6", "verified")])


class UkUsMembersTest(unittest.TestCase):
    """The UK and US members filed 2026-12-06 were proposed from the held text and not reviewed."""

    def test_uk_and_us_members_are_valid_and_unverified_until_reviewed(self) -> None:
        from citebot import concepts

        mine = [m for m in concepts.load_members(_REAL_MEMBERS) if m.jurisdiction in {"GB", "US"}]
        self.assertGreaterEqual(len(mine), 30)
        for member in mine:
            self.assertEqual(member.method, "human", member.key)
            if member.status == "unverified":
                self.assertIn("not yet reviewed", member.note, member.key)
        concept_ids = {m.concept_id for m in mine}
        self.assertTrue({"suspicious-activity-reporting", "beneficial-ownership", "vasp-licensing", "travel-rule"} <= concept_ids)


if __name__ == "__main__":
    unittest.main()
