"""Germany: the gii-norm XML converter and '§' citations. No network, no real pack."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from citebot import jurisdictions, lookup
from citebot.ingest.de_gii import sections, version_of

_XML = """<dokumente>
<norm><metadaten><ausfertigung-datum>2017-06-23</ausfertigung-datum>
<standangabe><standtyp>Stand</standtyp><standkommentar>Zuletzt geändert durch Art. 1 G v. 29.6.2026 I Nr. 1</standkommentar></standangabe>
<standangabe><standtyp>Hinweis</standtyp><standkommentar>Änderung durch G v. 1.9.2026 noch nicht berücksichtigt</standkommentar></standangabe>
<standangabe><standtyp>Sonst</standtyp><standkommentar>Ersetzt G v. 1.1.2030</standkommentar></standangabe>
</metadaten></norm>
<norm><metadaten><enbez>§ 10</enbez><titel>Sorgfaltspflichten</titel></metadaten><textdaten><text><Content>
<P>(1) Die Pflichten sind:<DL><DT>1.</DT><DD><LA>die Identifizierung,</LA></DD><DT>2.</DT><DD><LA>die Prüfung.</LA></DD></DL></P>
<P>(2) Mehr.</P></Content></text></textdaten></norm>
<norm><metadaten><enbez>§ 11</enbez><titel>(weggefallen)</titel></metadaten><textdaten><text><Content><P>-</P></Content></text></textdaten></norm>
<norm><metadaten><enbez>Anlage 1</enbez></metadaten><textdaten><text><Content><P>Annex.</P></Content></text></textdaten></norm>
</dokumente>"""


class DeConverterTest(unittest.TestCase):
    def test_sections_list_items_and_what_is_left_out(self) -> None:
        held = sections(ET.fromstring(_XML))
        self.assertEqual([(n, h) for n, h, _t in held], [("10", "Sorgfaltspflichten")])
        self.assertEqual(held[0][2], "(1) Die Pflichten sind:\n1. die Identifizierung,\n2. die Prüfung.\n(2) Mehr.")

    def test_the_version_is_the_last_amendment_not_a_remark(self) -> None:
        self.assertEqual(version_of(ET.fromstring(_XML)), "2026-06-29")


class DeCitationTest(unittest.TestCase):
    def test_paragraph_sign_and_labels(self) -> None:
        self.assertEqual(lookup._parse_alias("DE", "ZAG § 17"), ("zag_2018", "17"))
        self.assertEqual(lookup._parse_alias("DE", "BDSG §26"), ("bdsg_2018", "26"))
        self.assertEqual(jurisdictions.article_label("DE", "25a", "gwg_2017"), "§ 25a")


if __name__ == "__main__":
    unittest.main()
