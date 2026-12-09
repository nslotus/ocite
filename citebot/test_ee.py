"""Estonia: the Riigi Teataja XML converter and superscript section numbers. No network, no real pack."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from unittest import mock

from citebot import jurisdictions, lookup
from citebot.ingest.ee_rt import EeRtConverter, sections

_XML = """<oigusakt xmlns="tyviseadus_1_10.02.2010"><metaandmed><terviktekstiGrupiID>1</terviktekstiGrupiID>
<kehtivus><kehtivuseAlgus>2026-01-01+02:00</kehtivuseAlgus><kehtivuseLopp>2027-06-29</kehtivuseLopp></kehtivus>
</metaandmed><sisu><peatykk>
<paragrahv><paragrahvNr>63</paragrahvNr><paragrahvPealkiri>Kapital</paragrahvPealkiri>
 <loige><kuvatavNr>(1)</kuvatavNr><sisuTekst><tavatekst>Vaata § 60<sup>2</sup> ja</tavatekst>
   <viide><kuvatavTekst>seadust</kuvatavTekst><viideURID><viideURI>x</viideURI></viideURID></viide><tavatekst>.</tavatekst></sisuTekst>
  <alampunkt><kuvatavNr>1&lt;sup&gt;1&lt;/sup&gt;)</kuvatavNr><sisuTekst><tavatekst>kaaslane;</tavatekst></sisuTekst></alampunkt></loige>
 <loige><kuvatavNr>(2)</kuvatavNr><muutmismarge><tavatekst>Kehtetu - </tavatekst></muutmismarge></loige></paragrahv>
<paragrahv><paragrahvNr ylaIndeks="1">63</paragrahvNr><loige><sisuTekst><tavatekst>Lisatud.</tavatekst></sisuTekst></loige></paragrahv>
<paragrahv><paragrahvNr>631</paragrahvNr><loige><sisuTekst><tavatekst>Muu.</tavatekst></sisuTekst></loige></paragrahv>
<paragrahv><paragrahvNr>64</paragrahvNr><muutmismarge><tavatekst>Kehtetu - </tavatekst></muutmismarge></paragrahv>
<paragrahv><paragrahvNr kehtiv="0">65</paragrahvNr><sisuTekst><tavatekst> – </tavatekst></sisuTekst></paragrahv>
<paragrahv><paragrahvNr>66</paragrahvNr><sisuTekst><HTMLKonteiner>&lt;p&gt;amends another act&lt;/p&gt;</HTMLKonteiner></sisuTekst></paragrahv>
</peatykk></sisu></oigusakt>"""


class EeSectionsTest(unittest.TestCase):
    def test_text_superscripts_and_what_is_left_out(self) -> None:
        held = sections(ET.fromstring(_XML))
        self.assertEqual([key for key, _h, _t in held], ["63", "63s1", "631"])
        self.assertEqual(held[0][2], "(1) Vaata § 60² ja seadust.\n1¹) kaaslane;\n(2) [Kehtetu]")

    def test_a_file_out_of_force_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "1.akt"
            path.write_text(_XML, encoding="utf-8")
            self.assertEqual(len(EeRtConverter(today=date(2026, 6, 1)).convert([path])), 1)
            for day in (date(2025, 12, 31), date(2027, 6, 30)):
                self.assertEqual(EeRtConverter(today=day).convert([path]), [])

    def test_the_site_is_never_fetched(self) -> None:
        self.assertTrue(EeRtConverter.offline_only)


class EeCitationTest(unittest.TestCase):
    def test_a_superscript_section_is_never_read_as_another_number(self) -> None:
        for typed in ("RahaPTS 7¹", "RahaPTS § 7¹", "rahapts 7^1", "RahaPTS 7-1", "RahaPTS 7s1", "RahaPTS § 7¹ lg 2"):
            self.assertEqual(lookup._parse_alias("EE", typed), ("1040739", "7s1"), typed)
        for typed in ("RahaPTS 71", "RahaPTS § 71 (2)", "RahaPTS 71 lg 2 p 3"):
            self.assertEqual(lookup._parse_alias("EE", typed), ("1040739", "71"), typed)
        self.assertEqual(lookup._parse_alias("EE", "KrüTS 5"), ("1059031", "5"))
        self.assertEqual(jurisdictions.article_label("EE", "7s1", "1040739"), "§ 7¹")
        self.assertEqual(jurisdictions.article_label("EE", "71", "1040739"), "§ 71")


class ButtonCitationTest(unittest.TestCase):
    def test_every_held_act_answers_its_own_id(self) -> None:
        """The Unlock and full-text buttons cite '<native id> <stored key>'."""
        def held(code: str, native: str, article: str):  # a row exists only under the act's own country
            return (code, native, article) if jurisdictions.instrument(native, code) else None

        with mock.patch.object(lookup, "_fetch", side_effect=held),                 mock.patch.object(lookup, "_fetch_range", return_value=None):
            for item in jurisdictions.all_jurisdictions():
                for act in item.instruments:
                    if not act.link_only and item.id_style != "law_number":
                        self.assertEqual(lookup.cite(f"{act.native_id} 5"), (item.code, act.native_id, "5"))


if __name__ == "__main__":
    unittest.main()
