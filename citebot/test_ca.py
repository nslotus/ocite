"""Canada: the XML converter and decimal section numbers. No network, no real pack."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from citebot import jurisdictions, lookup
from citebot.ingest.ca_justice import sections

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
