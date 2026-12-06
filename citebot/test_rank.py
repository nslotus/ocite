"""Plain-language ranking. BM25 plus the optional local embedding. No network."""

from __future__ import annotations

import os
import sqlite3
import unittest

from citebot.rank import embedding_provider, rank_articles


class RankTest(unittest.TestCase):
    def setUp(self) -> None:
        self._provider = os.environ.get("EMBEDDING_PROVIDER")
        self.con = sqlite3.connect(":memory:")
        self.con.execute(
            """
            create table articles (
                jurisdiction text, instrument_id text, title text, article text,
                heading text, text text, text_date text, url text,
                language text, eli text
            )
            """
        )
        rows = [
            (
                "EU", "32016R0679", "Regulation (EU) 2016/679", "17", "Right to erasure",
                "The data subject shall have the right to erasure of personal data without undue delay. This is the right to be forgotten.",
                "2016-04-27", "https://eur-lex.europa.eu/", "en", "",
            ),
            (
                "CH", "235.1", "Bundesgesetz über den Datenschutz", "6", "Grundsätze",
                "Personendaten werden vernichtet oder anonymisiert, sobald sie zum Zweck der Bearbeitung nicht mehr erforderlich sind. Unrichtige Daten werden gelöscht.",
                "2023-09-01", "https://www.fedlex.admin.ch/", "de", "",
            ),
            (
                "CH", "235.1", "Bundesgesetz über den Datenschutz", "32", "Rechtsansprüche",
                "Die klagende Partei kann verlangen, dass Personendaten gelöscht oder vernichtet werden.",
                "2023-09-01", "https://www.fedlex.admin.ch/", "de", "",
            ),
            (
                "EU", "32014L0065", "Directive 2014/65/EU", "1", "Scope",
                "This directive applies to investment firms. Capital data belong in a balance sheet.",
                "2014-05-15", "https://eur-lex.europa.eu/", "en", "",
            ),
            (
                "EU", "32015L2366", "Directive (EU) 2015/2366", "4", "Payment account",
                "A customer may open a payment account with a payment service provider.",
                "2015-11-25", "https://eur-lex.europa.eu/", "en", "",
            ),
            (
                "CH", "955.0", "Geldwäschereigesetz", "9", "Meldepflicht",
                "Ein Finanzintermediär muss der Meldestelle unverzüglich Meldung erstatten, wenn er den begründeten Verdacht der Geldwäscherei hat.",
                "2023-01-01", "https://www.fedlex.admin.ch/", "de", "",
            ),
        ]
        self.con.executemany(
            """
            insert into articles
            (jurisdiction, instrument_id, title, article, heading, text, text_date, url, language, eli)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    def tearDown(self) -> None:
        self.con.close()
        if self._provider is None:
            os.environ.pop("EMBEDDING_PROVIDER", None)
        else:
            os.environ["EMBEDDING_PROVIDER"] = self._provider

    def test_deletion_query_surfaces_gdpr_17_and_fadp(self) -> None:
        for provider in ("none", "local"):
            os.environ["EMBEDDING_PROVIDER"] = provider
            self.assertEqual(embedding_provider(), provider)
            hits = rank_articles(self.con, "customer wants their data deleted", limit=3)
            keys = {(item.jurisdiction, item.instrument_id, item.article) for item in hits}
            self.assertIn(("EU", "32016R0679", "17"), keys, provider)
            self.assertIn(("CH", "235.1", "6"), keys, provider)
            self.assertNotEqual(hits[0].instrument_id, "32014L0065", provider)

    def test_suspicion_query_surfaces_the_swiss_reporting_duty(self) -> None:
        os.environ["EMBEDDING_PROVIDER"] = "none"
        hits = rank_articles(self.con, "when must a suspicion of money laundering be reported", limit=3)
        keys = {(item.instrument_id, item.article) for item in hits}
        self.assertIn(("955.0", "9"), keys)


if __name__ == "__main__":
    unittest.main()
