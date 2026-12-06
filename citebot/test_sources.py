"""Source URLs, the in-force Swiss file, and the Art. 126z duplicate."""

from __future__ import annotations

import os
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.ch_source import dedupe, latest_files, parse
from citebot.pack import build, connect
from citebot.sources import FEDLEX_CC, FEDLEX_NOTICE, eli_from_celex, eurlex_notice, fedlex_links, source_notice


class SourceTest(unittest.TestCase):
    def test_eu_eli_and_notice(self) -> None:
        self.assertEqual(eli_from_celex("32016R0679"), "http://data.europa.eu/eli/reg/2016/679/oj")
        self.assertEqual(eli_from_celex("02016R0679"), "http://data.europa.eu/eli/reg/2016/679/oj")
        self.assertEqual(eli_from_celex("32015L2366"), "http://data.europa.eu/eli/dir/2015/2366/oj")
        self.assertIsNone(eli_from_celex("not-a-celex"))
        notice = eurlex_notice(2026)
        self.assertIn("https://eur-lex.europa.eu/", notice)
        self.assertIn("European Union", notice)
        self.assertIn("1998–2026", notice)
        # Replies carry the notice the pack's licences table records (licences.json when the
        # pack has none): the EUR-Lex acknowledgement, which names the source. No pack here, so
        # the built pack on this machine, which may predate licences.json, is not read.
        with TemporaryDirectory() as tmp, mock.patch("citebot.pack.pack_path", return_value=Path(tmp) / "none.db"):
            self.assertEqual(source_notice("EU"), "Source: EUR-Lex, © European Union, CC BY 4.0. Layout adapted by Ocite.")

    def test_fedlex_url_and_notice(self) -> None:
        url, eli = fedlex_links("951.311", "2025-11-25", "126z")
        self.assertEqual(url, "https://www.fedlex.admin.ch/eli/cc/2006/859/de#art_126z")
        self.assertEqual(eli, "https://fedlex.data.admin.ch/eli/cc/2006/859/20251125")
        self.assertIn("Dies ist keine amtliche Veröffentlichung.", FEDLEX_NOTICE)
        self.assertIn("Massgebend ist allein die Veröffentlichung durch die Bundeskanzlei.", FEDLEX_NOTICE)
        # The PublV sentence, then the attribution, which the notice itself does not name.
        self.assertEqual(source_notice("CH"), FEDLEX_NOTICE + " Source: Fedlex, Swiss Federal Chancellery.")
        self.assertIn("955.033.0", FEDLEX_CC)

    def test_future_consolidation_is_not_the_version_in_force(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root / "SR_952.02_2024-06-01_de.txt")
            _touch(root / "SR_952.02_2027-01-01_de.txt")
            _touch(root / "SR_956.1_2025-04-01_de.txt")
            _touch(root / "SR_956.1_2027-01-01_de.txt")
            _touch(root / "SR_950.1_2027-01-01_de.txt")
            picked = {sr: version for sr, version, _path in latest_files(root, date(2026, 11, 15))}
            self.assertEqual(picked["952.02"], "2024-06-01")
            self.assertEqual(picked["956.1"], "2025-04-01")
            self.assertNotIn("950.1", picked)

    def test_article_126z_keeps_the_longer_text(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "SR_951.311_2025-11-25_de.txt"
            path.write_text(
                "\n".join(
                    [
                        "Verordnung über die kollektiven Kapitalanlagen",
                        "(Kollektivanlagenverordnung, KKV)",
                        "",
                        "Art. 126y Vorheriger Artikel",
                        "Ein kurzer vorheriger Satz.",
                        "",
                        "Art. 126z Kurztitel",
                        "Kurz.",
                        "",
                        "Art. 126z Delegation",
                        "Die Fondsleitung darf Aufgaben nur delegieren wenn die Delegation schriftlich ist und die Aufsicht erhalten bleibt.",
                    ]
                ),
                encoding="utf-8",
            )
            _title, _short, _stand, rows = parse(path)
            numbered = [row for row in rows if row[0] == "126z"]
            self.assertEqual(len(numbered), 1)
            self.assertIn("schriftlich", numbered[0][2])
            self.assertEqual(dedupe([("126z", "Kurz", "Kurz."), ("126z", "Delegation", "Kurz.")])[0][1], "Delegation")

    def test_build_stores_the_in_force_text_and_the_source_url(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fedlex = root / "fedlex"
            fedlex.mkdir()
            (fedlex / "SR_952.02_2024-06-01_de.txt").write_text(_act("INFORCE952"), encoding="utf-8")
            (fedlex / "SR_952.02_2027-01-01_de.txt").write_text(_act("FUTURE952"), encoding="utf-8")
            (fedlex / "SR_951.311_2025-11-25_de.txt").write_text(
                "\n".join(
                    [
                        "Verordnung über die kollektiven Kapitalanlagen",
                        "",
                        "Art. 126z Kurztitel",
                        "Kurz.",
                        "",
                        "Art. 126z Delegation",
                        "Die Delegation muss schriftlich festgehalten werden und die Aufsicht bleibt bestehen.",
                    ]
                ),
                encoding="utf-8",
            )
            eu = root / "eu.db"
            _empty_eu(eu)
            pack = root / "pack.db"
            previous = os.environ.get("FEDLEX_DIR"), os.environ.get("EU_DB")
            os.environ["FEDLEX_DIR"] = str(fedlex)
            os.environ["EU_DB"] = str(eu)
            try:
                eu_count, ch_count = build(pack, today=date(2026, 11, 15))
            finally:
                if previous[0] is None:
                    os.environ.pop("FEDLEX_DIR", None)
                else:
                    os.environ["FEDLEX_DIR"] = previous[0]
                if previous[1] is None:
                    os.environ.pop("EU_DB", None)
                else:
                    os.environ["EU_DB"] = previous[1]
            self.assertEqual(eu_count, 0)
            self.assertGreaterEqual(ch_count, 2)
            con = connect(pack)
            try:
                texts = [row[0] for row in con.execute("select text from articles").fetchall()]
                joined = "\n".join(texts)
                self.assertIn("INFORCE952", joined)
                self.assertNotIn("FUTURE952", joined)
                rows = con.execute(
                    "select article, url, eli, language from articles where instrument_id = '951.311'"
                ).fetchall()
            finally:
                con.close()
            self.assertEqual(len(rows), 1)
            article, url, eli, language = rows[0]
            self.assertEqual(article, "126z")
            self.assertEqual(language, "de")
            self.assertIn("/eli/cc/2006/859/de#art_126z", url)
            self.assertIn("/eli/cc/2006/859/20251125", eli)

    def test_an_older_pack_without_language_still_cites(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack.db"
            con = sqlite3.connect(path)
            con.execute(
                """
                create table articles (
                    id integer primary key,
                    jurisdiction text, instrument_id text, title text, article text,
                    heading text, text text, text_date text, url text, consolidated integer
                )
                """
            )
            con.execute(
                """
                insert into articles
                (jurisdiction, instrument_id, title, article, heading, text, text_date, url, consolidated)
                values ('EU', '32016R0679', 'Regulation (EU) 2016/679', '17', 'Erasure', 'Right to erasure.', '2016-04-27', 'https://eur-lex.europa.eu/', 1)
                """
            )
            con.commit()
            con.close()
            previous = os.environ.get("CITE_PACK")
            os.environ["CITE_PACK"] = str(path)
            try:
                from citebot.lookup import cite

                item = cite("GDPR 17")
            finally:
                if previous is None:
                    os.environ.pop("CITE_PACK", None)
                else:
                    os.environ["CITE_PACK"] = previous
            self.assertIsNotNone(item)
            self.assertEqual(item.article, "17")
            self.assertEqual(item.text, "Right to erasure.")


def _touch(path: Path) -> None:
    path.write_text("Art. 1 Probe\nSatz.\n", encoding="utf-8")


def _act(marker: str) -> str:
    return f"Verordnung über die Banken\n\nArt. 1 Gegenstand\nDie Fassung {marker} regelt die Eigenmittel der Bank.\n"


def _empty_eu(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("create table provisions (id integer primary key, oid text, heading text, depth_name text)")
    con.execute(
        "create table provision_texts (provision_id integer, text_content text, version_date text, language text)"
    )
    con.commit()
    con.close()


if __name__ == "__main__":
    unittest.main()
