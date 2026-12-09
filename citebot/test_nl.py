"""Netherlands: the BWB XML converter. No network, no real pack."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from citebot import jurisdictions, lookup, sources
from citebot.ingest.nl_bwb import NlBwbConverter, articles

_XML = """<toestand bwb-id="BWBR0000001" inwerkingtreding="2026-07-01"><wetgeving><wet-besluit><wettekst>
<artikel status="goed"><kop><label>Artikel</label><nr>3</nr><titel>Onderzoek</titel></kop>
 <lid><lidnr>1</lidnr><al>De instelling <extref>verricht</extref> onderzoek.</al></lid>
 <lid><lidnr>2</lidnr><al>Het stelt in staat om:</al>
  <lijst><li><li.nr>a.</li.nr><al>te identificeren;</al></li></lijst></lid>
 <meta-data><jcis>not text</jcis></meta-data></artikel>
<artikel status="vervallen"><kop><nr>4</nr></kop><al><redactie>Vervallen</redactie></al></artikel>
<artikel status="nogniet"><kop><nr>5</nr></kop><al>Later.</al></artikel>
<artikel status="goed"><kop><nr>6</nr></kop><al><redactie>Wijzigt deze wet.</redactie></al></artikel>
</wettekst></wet-besluit></wetgeving></toestand>"""


class NlArticlesTest(unittest.TestCase):
    def test_paragraphs_items_and_what_is_left_out(self) -> None:
        held = articles(ET.fromstring(_XML))
        self.assertEqual([(n, h) for n, h, _t in held], [("3", "Onderzoek")])
        self.assertEqual(held[0][2], "1 De instelling verricht onderzoek.\n2 Het stelt in staat om:\na. te identificeren;")

    def test_dutch_hosts_are_never_fetched(self) -> None:
        self.assertTrue(NlBwbConverter.offline_only)


class NlCitationTest(unittest.TestCase):
    def test_names_and_labels(self) -> None:
        self.assertEqual(lookup._parse_alias("NL", "Wwft 3"), ("BWBR0024282", "3"))
        self.assertEqual(lookup._parse_alias("NL", "UAVG art. 22"), ("BWBR0040940", "22"))
        self.assertEqual(lookup._parse_alias("NL", "Sanctiewet 1977 10a"), ("BWBR0003296", "10a"))
        self.assertEqual(jurisdictions.article_label("NL", "10a", "BWBR0003296"), "Art. 10a")


class SourceNoticeTest(unittest.TestCase):
    def test_the_source_is_labelled_once(self) -> None:
        licence = {"notice": "Source: example.org, CC0. Adapted", "attribution": "Source: example.org (Ministry), CC0"}
        with mock.patch.object(sources, "licence_for", return_value=licence):
            self.assertEqual(sources.source_notice("NL"), "Source: example.org, CC0. Adapted")
        licence = {"notice": "Not official.", "attribution": "Source: example.org"}
        with mock.patch.object(sources, "licence_for", return_value=licence):
            self.assertEqual(sources.source_notice("NL"), "Not official. Source: example.org.")


if __name__ == "__main__":
    unittest.main()
