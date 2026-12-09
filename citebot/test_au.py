"""Australia: the EPUB converter, on a small hand-made file. No network, no real pack."""

from __future__ import annotations

import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from citebot.ingest.au_frl import convert_file, paragraphs, sections, title_id

_BODY = """<html><body>
<p class="TOC5"><span>1 Short title</span></p>
<p class="ActHead2">Part 1—Preliminary</p>
<p class="ActHead5"><span class="CharSectno">1</span>  Short title</p>
<p class="subsection">This Act may be cited as the Test Act.</p>
<p class="ActHead5"><span class="CharSectno">6A</span>  Cross‑border rules</p>
<p class="subsection">(1) The table is as follows:</p>
<table><tr><td><p class="Tabletext">Item</p></td><td><p class="Tabletext">Service</p></td></tr></table>
<p class="ActHead1">Schedule 1—Principles</p>
<p class="ActHead5">Overview</p>
<p class="SOText">Not a clause.</p>
<p class="ActHead5">11  Principle 11—security</p>
<p class="subsection">11.1 Keep it safe.</p>
<p class="ActHead1">Schedule 2—Other</p>
<p class="ActHead5">1  Not held</p>
<p class="subsection">Schedule 2 text.</p>
<p class="ENotesHeading2">Endnote 1</p>
<p class="subsection">Endnote text.</p>
</body></html>"""


def _epub(folder: Path) -> Path:
    path = folder / "text.epub"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("OEBPS/document_1/document_1.html", _BODY)
    (folder / "version.json").write_text(json.dumps(
        {"start": "2026-06-04T00:00:00", "year": 1988, "number": 119, "compilationNumber": "9",
         "registerId": "C0000C00000", "hasUnincorporatedAmendments": False}), encoding="utf-8")
    return path


class AuConverterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = _epub(Path(self.tmp.name))

    def test_body_sections_stop_at_the_schedules_and_keep_table_rows(self) -> None:
        held = sections(paragraphs(self.path), False)
        self.assertEqual([n for n, _h, _t in held], ["1", "6A"])
        self.assertEqual(held[1][1], "Cross-border rules")
        self.assertIn("Item | Service", held[1][2])
        self.assertNotIn("Schedule 2", " ".join(t for _n, _h, t in held))

    def test_schedule_one_holds_only_its_numbered_clauses(self) -> None:
        held = sections(paragraphs(self.path), True)
        self.assertEqual([(n, t) for n, _h, t in held], [("11", "11.1 Keep it safe.")])

    def test_conversion_labels_the_two_instruments_apart(self) -> None:
        work, expression, provisions = convert_file(self.path, "C1-sch1", "au-frl", "APPs", "Principles")
        self.assertEqual(work.work_uri, "/akn/au/act/act/1988/119-sch1")
        self.assertEqual(expression.version_date, "2026-06-04")
        self.assertIn("not the authorised version", expression.note)
        self.assertEqual(provisions[0].num, "APP 11")
        self.assertEqual(title_id("C1-sch1"), "C1")


if __name__ == "__main__":
    unittest.main()
