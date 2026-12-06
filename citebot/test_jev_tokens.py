"""Jev token counting: what a call costs. No network."""

from __future__ import annotations

import io
import json
import os
import unittest
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import jev


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JEV_CACHE": self.tmp.name + "/c.db", "TYPESAFE_API_KEY": "k"})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def _ask(self, payload: dict):
        with mock.patch("urllib.request.urlopen", return_value=_Reply(json.dumps(payload).encode())):
            return jev._REAL_ASK({"question": "q"}, {"a": {"type": "noul"}})

    def test_reported_tokens_are_counted_and_priced(self) -> None:
        answers = self._ask({"answers": {"a": {"noul": 0.9}}, "usage": {"input_tokens": 5000, "output_tokens": 3}})
        self.assertEqual(answers, {"a": {"noul": 0.9}})
        day, calls, tokens, est, cost = jev.token_usage(1)[0]
        self.assertEqual((calls, tokens, est), (1, 5000, 0))
        self.assertAlmostEqual(cost, 5000 * 0.042 / 1_000_000, places=6)

    def test_without_a_usage_field_the_size_is_estimated(self) -> None:
        self._ask({"answers": {"a": {"noul": 0.1}}})
        _day, calls, tokens, est, cost = jev.token_usage(1)[0]
        self.assertEqual((calls, tokens), (1, 0))
        self.assertGreater(est, 0)
        self.assertGreater(cost, 0)

    def test_failed_call_counts_a_call_but_no_tokens(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            self.assertIsNone(jev._REAL_ASK({"question": "q"}, {"a": {"type": "noul"}}))
        _day, calls, tokens, est, _cost = jev.token_usage(1)[0]
        self.assertEqual((calls, tokens, est), (1, 0, 0))

    def test_an_old_usage_table_gains_the_token_columns(self) -> None:
        import sqlite3

        path = self.tmp.name + "/old.db"
        con = sqlite3.connect(path)
        con.execute("create table usage (day text primary key, calls integer not null default 0, "
                    "hits integer not null default 0, capped integer not null default 0)")
        con.execute("insert into usage (day, calls) values ('2026-12-01', 4)")
        con.commit()
        con.close()
        with mock.patch.dict(os.environ, {"JEV_CACHE": path}):
            self.assertEqual(jev.token_usage(5)[0][:4], ("2026-12-01", 4, 0, 0))


if __name__ == "__main__":
    unittest.main()
