"""US federal law: what is kept from USLM and eCFR XML, how labels print, and how a citation is read."""

from __future__ import annotations

import gzip
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from citebot import jurisdictions, lookup
from citebot.ingest import us_gov as us

NS = "http://xml.house.gov/schemas/uslm/1.0"
USC = f"""<?xml version="1.0"?>
<uscDoc xmlns="{NS}" identifier="/us/usc/t26"><meta><property role="is-positive-law">no</property></meta><main>
<section identifier="/us/usc/t26/s1202"><num value="1202">§ 1202.</num><heading> Partial exclusion</heading>
 <subsection identifier="/us/usc/t26/s1202/a"><num value="a">(a)</num><heading> Exclusion</heading>
  <paragraph identifier="/us/usc/t26/s1202/a/1"><num value="1">(1)</num><heading> In general</heading>
   <chapeau>Gross income shall not include—</chapeau>
   <subparagraph identifier="/us/usc/t26/s1202/a/1/A"><num value="A">(A)</num><content>50 percent of the gain, and</content></subparagraph>
  </paragraph></subsection>
 <sourceCredit>(Added Pub. L. 103-66)</sourceCredit>
 <notes><note><p>Amendments: 2025 changed things.</p></note></notes></section>
<section identifier="/us/usc/t26/s174A"><num value="174A">§ 174A.</num><heading> Domestic research</heading>
 <content><p>A deduction is allowed.</p></content></section>
<section identifier="/us/usc/t26/s7"><num value="7">§ 7.</num><heading> [Repealed]</heading><content><p>Repealed.</p></content></section>
<section identifier="/us/usc/t26/s9"><num value="9">§ 9.</num><heading> Not on the list</heading><content><p>Other.</p></content></section>
</main></uscDoc>""".encode("utf-8")

ECFR = """<?xml version="1.0"?>
<DIV5 N="800" TYPE="PART"><HEAD>PART 800</HEAD><AUTH><HED>Authority:</HED><PSPACE>50 U.S.C. 4565.</PSPACE></AUTH>
<DIV6 N="A" TYPE="SUBPART"><HEAD>Subpart A</HEAD>
<DIV8 N="800.101" TYPE="SECTION"><HEAD>§ 800.101 Scope.</HEAD><P>(a) Section 721 authorizes review.</P><P>(b) Applies <I>broadly</I>.</P><CITA>[85 FR 3158]</CITA></DIV8>
<DIV8 N="800.102" TYPE="SECTION"><HEAD>§ 800.102 [Reserved]</HEAD></DIV8>
<DIV8 N="801.1" TYPE="SECTION"><HEAD>§ 801.1 Other part.</HEAD><P>Not part 800.</P></DIV8>
</DIV6></DIV5>""".encode("utf-8")


class UscTests(unittest.TestCase):
    def test_held_sections_lines_and_no_notes(self):
        found = {n: (h, b) for n, h, b in us.usc_sections(USC, "26", {"1202", "174a", "7"})}
        self.assertEqual(list(found), ["1202", "174A"])  # 7 is repealed, 9 is not on the list
        heading, body = found["1202"]
        self.assertEqual(heading, "Partial exclusion")
        self.assertEqual(body.splitlines(), [
            "(a) Exclusion",
            "(1) In general — Gross income shall not include—",
            "(A) 50 percent of the gain, and",
        ])
        self.assertNotIn("Pub. L.", body)
        self.assertNotIn("Amendments", body)
        self.assertEqual(found["174A"][1], "A deduction is allowed.")

    def test_a_hyphenated_section_id_with_an_en_dash_is_held(self):
        xml = USC.replace(b"/us/usc/t26/s174A", "/us/usc/t26/s78c–1".encode("utf-8"))
        found = us.usc_sections(xml, "26", us.make_keeper(["78*"]))
        self.assertEqual([n for n, _h, _b in found], ["78c-1"])

    def test_no_list_holds_every_live_section(self):
        self.assertEqual([n for n, _h, _b in us.usc_sections(USC, "26", None)], ["1202", "174A", "9"])

    def test_convert_usc_from_a_zip_and_the_download_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "usc-26"
            folder.mkdir()
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("usc26.xml", USC)
            (folder / "usc.zip").write_bytes(buffer.getvalue())
            (folder / "download.html").write_text(
                "<p>All files are current through Public Law 119-149 (November 23, 2026).</p>", encoding="utf-8")
            work, expression, provisions = us.convert_usc(folder / "usc.zip", "usc-26", "us-usc", "IRC", "IRC", {"1202"})
        self.assertEqual(work.jurisdiction, "us")
        self.assertEqual(expression.version_date, "2026-11-23")
        self.assertIn("Public Law 119-149", expression.note)
        self.assertIn("Not enacted into positive law", expression.note)
        self.assertEqual([p.eid for p in provisions], ["art_1202"])
        self.assertEqual(provisions[0].num, "§ 1202")


class CfrTests(unittest.TestCase):
    def test_sections_of_the_part_only(self):
        found = us.cfr_sections(ECFR, "800", None)
        self.assertEqual([n for n, _h, _b in found], ["101"])  # 102 is reserved, 801.1 is another part
        number, heading, body = found[0]
        self.assertEqual(heading, "Scope")
        self.assertEqual(body.splitlines(), ["(a) Section 721 authorizes review.", "(b) Applies broadly."])

    def test_gzip_is_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "part@2026-12-03.xml"
            path.write_bytes(gzip.compress(ECFR))
            work, expression, provisions = us.convert_cfr(path, "cfr-31-800", "us-ecfr", "31 CFR 800", "CFIUS", None)
        self.assertEqual(expression.version_date, "2026-12-03")
        self.assertEqual(provisions[0].num, "§ 800.101")
        self.assertEqual(provisions[0].eid, "art_101")


class CitationTests(unittest.TestCase):
    def parse(self, text):
        return lookup._PARSERS["us"]("US", text)

    def test_us_citation_forms(self):
        for text, expected in [
            ("26 USC 1202", ("usc-26", "1202")),
            ("26 U.S.C. § 1202", ("usc-26", "1202")),
            ("26 U.S.C. §1202(a)(1)", ("usc-26", "1202")),
            ("IRC 174A", ("usc-26", "174a")),
            ("IRC § 871", ("usc-26", "871")),
            ("31 CFR 800.241", ("cfr-31-800", "241")),
            ("31 C.F.R. § 800.241", ("cfr-31-800", "241")),
        ]:
            self.assertEqual(self.parse(text), expected, text)

    def test_a_title_the_pack_does_not_hold_is_not_read_as_held(self):
        self.assertIsNone(self.parse("12 USC 1829b"))
        self.assertIsNone(self.parse("12 CFR 1005.3"))
        self.assertIsNone(self.parse("17 CFR 240.10b-5"))

    def test_widened_forms(self):
        self.assertEqual(self.parse("15 USC 78j"), ("usc-15", "78j"))
        self.assertEqual(self.parse("15 U.S.C. § 78o-4"), ("usc-15", "78o4"))
        self.assertEqual(self.parse("15 USC 80a-3(a)"), ("usc-15", "80a3"))
        self.assertEqual(self.parse("31 USC 5318A"), ("usc-31", "5318a"))
        self.assertEqual(self.parse("BSA 5318"), ("usc-31", "5318"))
        self.assertEqual(self.parse("31 CFR 1010.311"), ("cfr-31-1010", "311"))
        self.assertEqual(self.parse("31 C.F.R. § 1022.210"), ("cfr-31-1022", "210"))

    def test_section_selection_by_range_and_prefix(self):
        keep = us.make_keeper(["1202", "5311..5336", "78*", "80a*"])
        for held in ("1202", "5311", "5318a", "5336", "5318-1", "78j", "78j-1", "78lll", "80a-3", "80a"):
            self.assertTrue(keep(held), held)
        for left in ("5310", "5337", "780", "781", "79", "80b-1", "1203"):
            self.assertFalse(keep(left), left)
        self.assertIsNone(us.make_keeper(None))

    def test_other_jurisdictions_do_not_claim_us_citations(self):
        for item in jurisdictions.all_jurisdictions():
            if item.code == "US":
                continue
            for text in ("26 USC 1202", "26 U.S.C. § 1202", "31 CFR 800.241", "IRC 1202"):
                self.assertIsNone(lookup._PARSERS[item.id_style](item.code, text), f"{item.code} read {text}")

    def test_labels(self):
        self.assertEqual(jurisdictions.article_label("US", "174a", "usc-26"), "§ 174A")
        self.assertEqual(jurisdictions.article_label("US", "241", "cfr-31-800"), "§ 800.241")
        self.assertEqual(jurisdictions.article_label("US", "78o4", "usc-15"), "§ 78O-4")
        self.assertEqual(jurisdictions.article_label("US", "311", "cfr-31-1010"), "§ 1010.311")
        self.assertEqual(jurisdictions.article_label("GB", "302b", "ukpga-2000-8"), "Section 302B")
        self.assertEqual(jurisdictions.article_label("CH", "49a", "220"), "Art. 49a")

    def test_uk_gdpr_card_also_carries_the_eurlex_attribution(self):
        from citebot import sources

        gdpr = sources._notice_extra("GB", "eur-2016-679")
        self.assertIn("EUR-Lex", gdpr)
        self.assertIn("CC BY 4.0", gdpr)
        self.assertEqual(sources._notice_extra("GB", "ukpga-2018-12"), "")  # DPA 2018 is UK text only
        self.assertEqual(sources._notice_extra("US", "usc-26"), "")

    def test_uk_gdpr_notice_flags_the_pending_commissioner_edit(self):
        from citebot import sources

        note = sources._text_note("GB", "eur-2016-679")
        self.assertIn("Commissioner", note)
        self.assertIn("SI 2026/386", note)
        self.assertEqual(sources._text_note("GB", "ukpga-2018-12"), "")
        self.assertEqual(sources._text_note("US", "usc-26"), "")
        self.assertIn("Commissioner", sources.source_notice("GB", "eur-2016-679"))

    def test_licences_are_public_domain_and_checked(self):
        from citebot.ingest import registry

        licences = registry.load_licences()
        for name in ("us-usc", "us-ecfr"):
            self.assertEqual(licences[name]["commercial_ok"], 1)
            self.assertTrue(registry.terms_checked(licences[name]))
        self.assertIn("prima facie", licences["us-usc"]["notice"])
        self.assertIn("not the official CFR", licences["us-ecfr"]["notice"])


if __name__ == "__main__":
    unittest.main()
