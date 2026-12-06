"""UK law from legislation.gov.uk: what is kept, what is left out, and how a citation is read."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from citebot import jurisdictions, lookup, present
from citebot.ingest import uk_legislation as uk
from citebot.ingest.base import FetchResult
from citebot.match import Named

NS = ('xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0" '
      'xmlns:uk="https://www.legislation.gov.uk/namespaces/UK-AKN" '
      'xmlns:ukl="http://www.legislation.gov.uk/namespaces/legislation"')

ACT = f"""<?xml version="1.0" encoding="utf-8"?>
<akomaNtoso {NS}><act name="ukpga"><meta><identification source="#">
<FRBRWork><FRBRthis value="http://www.legislation.gov.uk/id/ukpga/2000/8"/></FRBRWork>
<FRBRExpression><FRBRdate date="2026-07-15" name="validFrom"/></FRBRExpression></identification>
<proprietary><uk:status href="#section-3" refersTo="#status-repealed"/>
<uk:status href="#section-5" refersTo="#status-prospective"/>
<uk:status href="#section-1-3" refersTo="#status-prospective"/></proprietary></meta>
<preface><block name="docTitle"><docTitle>Test Act 2000</docTitle></block></preface>
<body>
<section eId="section-1"><num>1.</num><heading>The FCA</heading>
 <subsection eId="section-1-1"><num>(1)</num><content><p>The body is
   <ins ukl:ChangeId="x"><noteRef href="#key-1" uk:name="commentary" class="commentary"/>renamed</ins> the FCA<del>, and more words</del>.</p></content></subsection>
 <subsection eId="section-1-2"><num>(2)</num><intro><p>It must:</p></intro>
  <level class="para1" eId="section-1-2-a"><num>(a)</num><content><p>act fairly;</p></content></level>
  <level class="para1" eId="section-1-2-b"><num>(b)</num><content><p>. . . . . .</p></content></level></subsection>
 <subsection eId="section-1-3"><num>(3)</num><content><p>Not yet in force.</p></content></subsection>
</section>
<section eId="section-2"><num>2.</num><heading>Repealed by dots</heading><content><p>. . . . . . . .</p></content></section>
<section eId="section-3"><num>3.</num><heading>Repealed by status</heading><content><p>Words.</p></content></section>
<section eId="section-3An"><num>3A</num><heading> Added later</heading><content><p>Plain text.</p></content></section>
<section eId="section-5"><num>5.</num><heading>Prospective</heading><content><p>Later.</p></content></section>
<hcontainer name="schedule" eId="schedule-1"><num>SCHEDULE 1</num>
 <paragraph eId="schedule-1-paragraph-1"><num>1.</num><content><p>Not held.</p></content></paragraph></hcontainer>
</body></act></akomaNtoso>
"""

REGULATIONS = f"""<?xml version="1.0" encoding="utf-8"?>
<akomaNtoso {NS}><act name="uksi"><meta><identification source="#">
<FRBRExpression><FRBRdate date="2026-06-30" name="validFrom"/></FRBRExpression></identification></meta>
<body><hcontainer name="regulation" eId="regulation-27"><heading>Customer due diligence</heading><num>27.</num>
<content><p>Apply due diligence.</p></content></hcontainer></body></act></akomaNtoso>
"""

GDPR = f"""<?xml version="1.0" encoding="utf-8"?>
<akomaNtoso {NS}><act name="eur"><meta><identification source="#">
<FRBRExpression><FRBRdate date="2026-09-30" name="validFrom"/></FRBRExpression></identification></meta>
<body><article eId="article-5"><num>Article 5</num><heading>Principles</heading>
<paragraph eId="article-5-1"><num>1.</num><intro><p>Personal data shall be:</p></intro>
<level class="para1" eId="article-5-1-a"><num>(a)</num><content><p>processed lawfully;</p></content></level></paragraph>
</article></body></act></akomaNtoso>
"""


def _file(folder: Path, name: str, native: str, xml: str) -> Path:
    path = folder / native / name
    path.parent.mkdir(parents=True)
    path.write_text(xml, encoding="utf-8")
    return path


class ConvertTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _convert(self, xml: str, native: str):
        path = _file(self.root, "data.akn", native, xml)
        return uk.convert_file(path, native, "ogl-v3", "T")

    def test_sections_keep_their_numbers_headings_and_lines(self) -> None:
        work, expression, provisions = self._convert(ACT, "ukpga-2000-8")
        by = {p.eid: p for p in provisions}
        self.assertEqual(work.title, "Test Act 2000")
        self.assertEqual(expression.version_date, "2026-07-15")
        self.assertEqual(expression.source_format, "akn")
        self.assertEqual(by["art_1"].heading, "The FCA")
        self.assertEqual(by["art_1"].num, "Section 1")
        self.assertEqual(by["art_1"].text.splitlines()[0], "(1) The body is renamed the FCA.")
        self.assertEqual(by["art_1"].text.splitlines()[1:], ["(2) It must:", "(a) act fairly;"])

    def test_removed_words_repealed_and_unfinished_parts_are_left_out(self) -> None:
        _work, _expression, provisions = self._convert(ACT, "ukpga-2000-8")
        by = {p.eid: p for p in provisions}
        self.assertNotIn("more words", by["art_1"].text)
        self.assertNotIn("Not yet in force", by["art_1"].text)
        self.assertNotIn("(b)", by["art_1"].text)  # a paragraph that prints as dots
        self.assertEqual(sorted(by), ["art_1", "art_3a"])  # 2 dots, 3 repealed, 5 prospective, schedule not held
        self.assertEqual(by["art_3a"].num, "Section 3A")
        self.assertEqual(by["art_3a"].heading, "Added later")

    def test_regulations_and_articles(self) -> None:
        _w, _e, regs = self._convert(REGULATIONS, "uksi-2017-692")
        self.assertEqual((regs[0].eid, regs[0].num, regs[0].heading), ("art_27", "Regulation 27", "Customer due diligence"))
        _w, _e, arts = self._convert(GDPR, "eur-2016-679")
        self.assertEqual(arts[0].num, "Article 5")
        self.assertEqual(arts[0].text.splitlines(), ["1. Personal data shall be:", "(a) processed lawfully;"])

    def test_the_work_is_a_gb_act_under_its_legislation_gov_uk_address(self) -> None:
        work, expression, _p = self._convert(ACT, "ukpga-2000-8")
        self.assertEqual(work.work_uri, "/akn/gb/act/ukpga/2000/8")
        self.assertEqual(work.jurisdiction, "gb")
        self.assertEqual(expression.source_url, "https://www.legislation.gov.uk/ukpga/2000/8")

    def test_unapplied_amendments_are_reported_and_noted(self) -> None:
        marked = ACT.replace("</proprietary>", '<ukm:UnappliedEffects xmlns:ukm="http://www.legislation.gov.uk/namespaces/metadata">'
                             '<ukm:UnappliedEffect AffectedProvisions="s. 1(2)" AffectingURI="http://www.legislation.gov.uk/id/uksi/2026/386"/>'
                             "</ukm:UnappliedEffects></proprietary>")
        path = _file(self.root, "data.akn", "ukpga-2000-8", marked)
        messages: list[str] = []
        _work, expression, _p = uk.convert_file(path, "ukpga-2000-8", "ogl-v3", "T", messages=messages)
        self.assertIn("1 amendments it has not applied", expression.note)
        self.assertEqual(len(messages), 1)
        self.assertIn("uksi/2026/386", messages[0])

    def test_a_file_without_a_date_or_sections_is_skipped(self) -> None:
        self.assertIsNone(self._convert(ACT.replace('name="validFrom"', 'name="other"'), "ukpga-2000-8"))

    def test_fetch_asks_for_each_act_as_akn_and_convert_reads_it_offline(self) -> None:
        asked = []

        class Fake:
            def get(self, url, dest, headers=None):
                asked.append((url, (headers or {}).get("Accept")))
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(REGULATIONS, encoding="utf-8")
                return FetchResult(dest, True, 200)

        converter = uk.UkLegislationConverter(fetcher=Fake(), natives=["uksi-2017-692"])
        paths = converter.fetch(self.root / "gb")
        self.assertEqual(asked, [("https://www.legislation.gov.uk/uksi/2017/692/data.akn", "application/akn+xml")])
        out = converter.convert(paths)
        self.assertEqual([item[0].native_id for item in out], ["uksi-2017-692"])
        self.assertEqual(out[0][0].short_name, "MLR 2017")  # from the registry

    def test_the_converter_runs_under_the_open_government_licence(self) -> None:
        from citebot.ingest.registry import check_licence, converters

        self.assertIn("uk-legislation", converters())
        licence = check_licence("ogl-v3")
        self.assertEqual(licence["commercial_ok"], 1)
        self.assertIn("Open Government Licence", licence["attribution"])
        self.assertIn("not the official version", licence["notice"])


class RegistryTest(unittest.TestCase):
    def test_every_uk_instrument_has_a_listed_act(self) -> None:
        for inst in jurisdictions.instruments("GB"):
            kind, year, number = uk.native_parts(inst.native_id)
            self.assertTrue(year.isdigit() and number.isdigit(), inst.native_id)
            self.assertEqual(inst.official_url, f"https://www.legislation.gov.uk/{kind}/{year}/{number}")

    def test_the_unit_follows_the_act(self) -> None:
        self.assertEqual(jurisdictions.article_label("GB", "19", "ukpga-2000-8"), "Section 19")
        self.assertEqual(jurisdictions.article_label("GB", "5", "eur-2016-679"), "Article 5")
        self.assertEqual(jurisdictions.article_label("GB", "27", "uksi-2017-692"), "Regulation 27")
        self.assertEqual(jurisdictions.article_label("EU", "17"), "Article 17")

    def test_a_typed_uk_citation_names_the_act_and_section(self) -> None:
        for text, native, article in (
            ("DPA 2018 s 19", "ukpga-2018-12", "19"),
            ("dpa 2018 section 19", "ukpga-2018-12", "19"),
            ("FSMA 19", "ukpga-2000-8", "19"),
            ("UK GDPR Article 5", "eur-2016-679", "5"),
            ("MLR 2017 reg 27", "uksi-2017-692", "27"),
            ("POCA 330", "ukpga-2002-29", "330"),
            ("FSMA 2000 19", "ukpga-2000-8", "19"),
            ("MLR 2017 27", "uksi-2017-692", "27"),
            ("POCA 2002 330", "ukpga-2002-29", "330"),
            ("DPA 2018 19", "ukpga-2018-12", "19"),
            ("ECCTA 2023 s 199", "ukpga-2023-56", "199"),
            ("Data Protection Act 2018 section 19", "ukpga-2018-12", "19"),
        ):
            self.assertEqual(lookup._parse_alias("GB", text), (native, article), text)
        self.assertIsNone(lookup._parse_alias("GB", "Banking Act 5"))

    def test_the_card_prints_the_chapter_or_si_number(self) -> None:
        self.assertEqual(jurisdictions.id_label("GB", "ukpga-2000-8"), "2000 c. 8")
        self.assertEqual(jurisdictions.id_label("GB", "uksi-2017-692"), "SI 2017/692")
        self.assertEqual(jurisdictions.id_label("EU", "32016R0679"), "CELEX 32016R0679")

    def test_the_footer_names_the_source_and_the_licence_once(self) -> None:
        from citebot.sources import source_notice

        notice = source_notice("GB", "ukpga-2000-8")
        self.assertEqual(notice.count("Open Government Licence"), 1)
        self.assertEqual(notice.count("legislation.gov.uk"), 1)
        self.assertIn("not the official version", notice)

    def test_eu_names_keep_their_priority(self) -> None:
        self.assertEqual(lookup._parse_celex("EU", "GDPR 5"), ("32016R0679", "5"))

    def test_uk_text_is_shown_one_paragraph_per_line(self) -> None:
        item = Named(jurisdiction="GB", instrument_id="ukpga-2018-12", title="Data Protection Act 2018", article="1",
                     heading="Overview", text="(1)  First.\n(2) Second   line.\n\n(a) Point;", text_date="2026-09-30",
                     url="", score=0)
        self.assertEqual(present.body_text(item), "(1) First.\n(2) Second line.\n(a) Point;")
        self.assertEqual(present.article_label(item), "Section 1")
        self.assertIn("UK law", present.lead(item))


if __name__ == "__main__":
    unittest.main()
