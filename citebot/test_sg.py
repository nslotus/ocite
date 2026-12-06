"""Singapore law from SSO: what is kept, the extraction window, and that a refusal stops the fetch."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from citebot.ingest import registry
from citebot.ingest import sg_sso as sg

SECTION = (
    '<div class="prov1"><table width="100%"><tr><td class="prov1Hdr" id="pr285-">'
    '<span class="noBold"></span><span class="">{heading}</span></td></tr></table>'
    '<table width="100%"><tr><td class="prov1Txt"><strong>{number}.</strong><a name="pr285-ps1-"></a>'
    '<span class="prov2TxtIL">&#8212;(1)&#xA0;&#xA0;{first}'
    '<table class="p1_1" width="100%"><tr><td class="p1No">(<em>a</em>)</td><td class="pTxt">one;</td></tr>'
    '<tr><td class="p1No">(<em>b</em>)</td><td class="pTxt">two.<div class="amendNote">[34/2012]</div></td></tr></table></span>'
    '<a name="pr285-ps2-"></a><table width="100%"><tr><td class="prov2Txt">(2)&#xA0;&#xA0;A second '
    'subsection under subsection&#160;(1)(<em>b</em>).<div class="amendNote">[2/2009]</div></td></tr></table>'
    '</td></tr></table></div>'
)
REPEALED = ('<div class="prov1"><table><tr><td class="prov1Hdr" id="pr9-"></td></tr></table><table><tr>'
            '<td class="prov1Txt"><strong>9.</strong>&#8212;[Repealed by Act 5 of 2005]</td></tr></table></div>')
PAGE = (
    '<html><head><title>Test Act 2001 - Singapore Statutes Online</title></head><body>'
    '<div class="status-value">Current version<br />as at 30 Oct 2026</div>'
    '<div id="legisContent">'
    + SECTION.format(number="285", heading="Requirement", first="A person must do these&#160;&#8212;")
    + REPEALED
    + SECTION.format(number="302B", heading="Small offers", first="Another rule&#160;&#8212;")
    + "</div></body></html>"
)


def write(folder: Path, name: str = "whole.html", text: str = PAGE) -> Path:
    path = folder / "TST2001" / name
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


class ParseTests(unittest.TestCase):
    def test_sections_keep_numbers_lines_and_amendment_notes(self):
        found = {number: (heading, body) for number, heading, body in sg.sections(PAGE)}
        self.assertEqual(list(found), ["285", "302B"])  # the repealed section is left out
        heading, body = found["285"]
        self.assertEqual(heading, "Requirement")
        self.assertEqual(body.splitlines(), [
            "(1) A person must do these —",
            "(a) one;",
            "(b) two. [34/2012]",
            "(2) A second subsection under subsection (1)(b). [2/2009]",
        ])

    def test_version_comes_from_the_current_version_stamp(self):
        self.assertEqual(sg._version(PAGE), "2026-10-30")
        self.assertEqual(sg._version("<p>nothing</p>"), "")

    def test_convert_file_makes_sections_of_the_act(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp))
            work, expression, provisions = sg.convert_file(path, "TST2001", "sso-agc", "TST", "Test Act 2001")
        self.assertEqual(work.jurisdiction, "sg")
        self.assertEqual(work.native_id, "TST2001")
        self.assertEqual(expression.version_date, "2026-10-30")
        self.assertEqual([p.eid for p in provisions], ["art_285", "art_302b"])
        self.assertEqual(provisions[1].num, "Section 302B")
        self.assertTrue(all(p.as_of == "2026-10-30" for p in provisions))

    def test_a_page_without_sections_or_stamp_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = write(Path(tmp), text="<html><body>Forbidden</body></html>")
            self.assertIsNone(sg.convert_file(empty, "TST2001", "sso-agc", "TST"))

    def test_convert_works_without_a_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp))
            converter = sg.SgSsoConverter(acts=["TST2001"])
            with __import__("citebot.ingest.base", fromlist=["no_network"]).no_network():
                self.assertEqual(len(converter.convert([path])), 1)


class WindowTests(unittest.TestCase):
    def test_window_is_19_to_23_utc(self):
        at = lambda hour: datetime(2026, 12, 6, hour, 30, tzinfo=timezone.utc)  # noqa: E731
        self.assertFalse(sg.in_window(at(18)))
        self.assertTrue(sg.in_window(at(19)))
        self.assertTrue(sg.in_window(at(22)))
        self.assertFalse(sg.in_window(at(23)))
        self.assertEqual(sg.next_window(at(23)), datetime(2026, 12, 7, 19, tzinfo=timezone.utc))
        self.assertEqual(sg.next_window(at(8)), datetime(2026, 12, 6, 19, tzinfo=timezone.utc))


class FetchTests(unittest.TestCase):
    NIGHT = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    DAY = datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)

    def converter(self, replies, now, acts=("AAA2001", "BBB2001", "CCC2001")):
        self.asked: list[str] = []
        self.slept: list[float] = []
        queue = list(replies)

        def opener(url):
            self.asked.append(url)
            return queue.pop(0)

        return sg.SgSsoConverter(acts=list(acts), now=lambda: now, opener=opener, sleep=self.slept.append)

    def test_outside_the_window_nothing_is_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            converter = self.converter([], self.DAY)
            self.assertEqual(converter.fetch(Path(tmp)), [])
            self.assertEqual(self.asked, [])
            self.assertIn("outside the SSO extraction window", converter.messages[0])

    def test_outside_the_window_files_on_disk_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "AAA2001" / "whole.html"
            old.parent.mkdir()
            old.write_text(PAGE, encoding="utf-8")
            converter = self.converter([], self.DAY, acts=["AAA2001"])
            self.assertEqual(converter.fetch(Path(tmp)), [old])
            self.assertEqual(self.asked, [])

    def test_requests_are_spaced_and_a_refusal_stops_everything(self):
        whole = ("<div class=\"prov1\"></div>" * 5 + PAGE).encode()
        with tempfile.TemporaryDirectory() as tmp:
            converter = self.converter([(200, whole), (202, b""), (200, whole)], self.NIGHT)
            out = converter.fetch(Path(tmp))
            self.assertEqual([p.parent.name for p in out], ["AAA2001"])
            self.assertEqual(len(self.asked), 2)  # no third request and no retry after the 202
            self.assertEqual(self.slept, [sg.SPACING])
            self.assertTrue(any("HTTP 202" in m and "stopped" in m for m in converter.messages))
            self.assertFalse((Path(tmp) / "BBB2001").exists())

    def test_a_page_that_is_not_a_whole_act_is_not_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            converter = self.converter([(200, b"<html>lazy shell</html>")], self.NIGHT, acts=["AAA2001"])
            self.assertEqual(converter.fetch(Path(tmp)), [])
            self.assertFalse((Path(tmp) / "AAA2001").exists())


class GateTests(unittest.TestCase):
    def test_sso_text_is_not_sold_until_the_owner_approves(self):
        licences = registry.load_licences()
        self.assertIn("sso-agc", licences)
        self.assertFalse(registry.terms_checked(licences["sso-agc"]))
        self.assertIn("sg-sso", registry.converters())


if __name__ == "__main__":
    unittest.main()
