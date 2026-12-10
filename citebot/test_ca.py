"""Canada: the XML converter and decimal section numbers. No network, no real pack."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from citebot import jurisdictions, lookup
from citebot.ingest.ca_justice import principles, sections

_XML = """<Statute><Body>
<Section><MarginalNote>Compliance program</MarginalNote><Label>9.6</Label>
 <Subsection><Label>(1)</Label><Text>Every entity shall:</Text>
  <Paragraph><Label>(a)</Label><Text>do this;</Text></Paragraph>
  <Paragraph><Label>(b)</Label><Repealed>[Repealed, 2020]</Repealed></Paragraph>
  <Paragraph><Label>(c)</Label><Text>do that.</Text></Paragraph>
 </Subsection>
 <HistoricalNote><HistoricalNoteSubItem>2000, c. 17</HistoricalNoteSubItem></HistoricalNote>
</Section>
<Section><Label>84 to 96</Label><Text><Repealed>[Repealed]</Repealed></Text></Section>
</Body></Statute>"""


class CaConverterTest(unittest.TestCase):
    def test_repealed_text_and_history_are_left_out(self) -> None:
        held = sections(ET.fromstring(_XML))
        self.assertEqual([(n, h) for n, h, _t in held], [("9.6", "Compliance program")])
        self.assertEqual(held[0][2], "(1) Every entity shall:\n(a) do this;\n(c) do that.")


_SCHEDULES = """<Statute>
<Schedule><ScheduleFormHeading><Label>SCHEDULE 2</Label></ScheduleFormHeading>
 <DocumentInternal><GroupHeading><TitleText>9.9 Not this one</TitleText></GroupHeading>
  <Provision><Text>other</Text></Provision></DocumentInternal></Schedule>
<Schedule><ScheduleFormHeading><Label>SCHEDULE 1</Label></ScheduleFormHeading><DocumentInternal>
 <GroupHeading><TitleText>4.1 Principle 1 - Accountability</TitleText></GroupHeading>
 <Provision><Text>An organization is responsible.</Text></Provision>
 <Provision><Text><Emphasis>4.1.1</Emphasis></Text>
  <Provision><Text>It includes</Text>
   <Provision><Label>(a)</Label><Text>procedures.</Text></Provision></Provision></Provision>
 <Provision><Text>Note: There are exceptions.</Text></Provision>
 <GroupHeading><TitleText>4.10 Principle 10 - Challenging Compliance</TitleText></GroupHeading>
 <Provision><Text>Complain.</Text></Provision>
</DocumentInternal></Schedule></Statute>"""


class CaScheduleTest(unittest.TestCase):
    def test_only_schedule_one_with_its_numbers_and_letters(self) -> None:
        held = principles(ET.fromstring(_SCHEDULES))
        self.assertEqual([n for n, _h, _t in held], ["4.1", "4.10"])
        self.assertEqual(held[0][2], "An organization is responsible.\n4.1.1 It includes\n(a) procedures."
                                     "\nNote: There are exceptions.")

    def test_the_schedule_is_cited_by_its_own_name(self) -> None:
        self.assertEqual(lookup._parse_alias("CA", "PIPEDA Schedule 1 4.3"), ("P-8.6-sch1", "4d3"))
        self.assertEqual(lookup._parse_alias("CA", "PIPEDA 4.01"), ("P-8.6", "4d01"))
        self.assertEqual(jurisdictions.article_label("CA", "4d3", "P-8.6-sch1"), "Clause 4.3")


class CaCitationTest(unittest.TestCase):
    def test_decimal_numbers_are_typed_stored_and_printed(self) -> None:
        for typed in ("PCMLTFA 9.6", "pcmltfa s. 9.6", "PCMLTFA 9d6", "PCMLTFA 9.6(1)"):
            self.assertEqual(lookup._parse_alias("CA", typed), ("P-24.501", "9d6"), typed)
        self.assertEqual(jurisdictions.article_label("CA", "9d6", "P-24.501"), "Section 9.6")
        self.assertEqual(jurisdictions.article_label("CA", "4d01", "P-8.6"), "Section 4.01")

    def test_other_countries_do_not_read_decimals(self) -> None:
        self.assertIsNone(lookup._parse_alias("GB", "FSMA 9.6"))


if __name__ == "__main__":
    unittest.main()
