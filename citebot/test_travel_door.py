"""Door tests for /trip. Run from the telegram folder:

    python -m unittest citebot.test_travel_door
"""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from citebot.travel_door import TripReply, answer, register_available

_NEEDS_REGISTER = unittest.skipUnless(register_available(), "the private travel register is not available")

_CLOSING = "It is not a finding that the trip is allowed."


def _without_disclaimer(body: str) -> str:
    return body.replace(_CLOSING, "")



# Jev calls the door counts go to a scratch counter, never data/jev_cache.db.
_JEV_CACHE = os.path.join(tempfile.gettempdir(), f"onfile-test-jev-{os.getpid()}.db")

@_NEEDS_REGISTER
class TravelDoorTest(unittest.TestCase):
    """The fixed-form reader in code. Jev is kept out so these stay offline."""

    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, {})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("TYPESAFE_API_KEY", None)

    def test_cheese_charges_with_route(self) -> None:
        reply = answer("cheese from CH to IT by road")
        self.assertIsInstance(reply, TripReply)
        self.assertTrue(reply.charge)
        self.assertEqual(reply.preview, "A travel-register answer is ready.")
        self.assertIn("Route:", reply.body)
        self.assertIn("cheese", reply.body)
        self.assertIn("from CH to IT", reply.body)
        self.assertIn("by road", reply.body)
        self.assertIn(_CLOSING, reply.body)
        self.assertNotIn("the trip is allowed", _without_disclaimer(reply.body).lower())
        with self.assertRaises(AttributeError):
            reply.charge = False  # type: ignore[misc]

    def test_flush_myth_charges(self) -> None:
        reply = answer("is it illegal to flush after 10pm to CH")
        self.assertTrue(reply.charge)
        self.assertEqual(reply.preview, "A travel-register answer is ready.")
        folded = reply.body.lower()
        self.assertTrue("myth" in folded or "no statute" in folded)
        self.assertIn(_CLOSING, reply.body)
        self.assertNotIn("myth", reply.preview.lower())

    def test_unknown_words_do_not_charge(self) -> None:
        reply = answer("xyzzy plugh from CH to IT by road")
        self.assertFalse(reply.charge)
        self.assertEqual(
            reply.body,
            "Nothing in the travel register matches this. "
            "The register's silence means unchecked, not allowed.",
        )
        self.assertEqual(reply.preview, reply.body)

    def test_ibuprofen_is_medicine_unless_the_register_matches(self) -> None:
        reply = answer("ibuprofen from CH to IT by road")
        if reply.charge:
            self.assertTrue(reply.charge)
            self.assertIn(_CLOSING, reply.body)
            self.assertNotIn("the trip is allowed", _without_disclaimer(reply.body).lower())
            return
        self.assertFalse(reply.charge)
        self.assertIn("Medicine is not in the travel register", reply.body)
        self.assertEqual(reply.preview, reply.body)

    def test_bad_place_names_the_token(self) -> None:
        reply = answer("cheese from CH to NOWHERE by road")
        self.assertFalse(reply.charge)
        self.assertIn("NOWHERE", reply.body)
        self.assertNotIn("\n", reply.body)
        self.assertEqual(reply.preview, reply.body)

    def test_unknown_mode_names_the_token(self) -> None:
        reply = answer("cheese from CH to IT by hovercraft")
        self.assertFalse(reply.charge)
        self.assertIn("hovercraft", reply.body)
        self.assertNotIn("\n", reply.body)

    def test_car_maps_to_road(self) -> None:
        reply = answer("cheese from CH to IT by car")
        self.assertTrue(reply.charge)
        self.assertIn("by road", reply.body)
        self.assertNotIn("the trip is allowed", _without_disclaimer(reply.body).lower())


if __name__ == "__main__":
    unittest.main()


@_NEEDS_REGISTER
class JevSwitchTest(unittest.TestCase):
    """The door asks the register for Jev only when TYPESAFE_API_KEY is set. No network here."""

    def _use_jev_for(self, env: dict) -> bool:
        from citebot import travel_door

        _places, lookup = travel_door._travel_modules()
        seen: list[bool] = []
        real = lookup.lookup

        def spy(query, trip, on_date, con, use_jev=True):
            seen.append(use_jev)
            return real(query, trip, on_date, con, use_jev=False)

        with mock.patch.dict(os.environ, {**env, "JEV_CACHE": _JEV_CACHE}, clear=False), mock.patch.object(lookup, "lookup", side_effect=spy):
            if "TYPESAFE_API_KEY" not in env:
                os.environ.pop("TYPESAFE_API_KEY", None)
            answer("cheese from CH to IT by road")
        return seen[0]

    def test_keyword_matcher_without_a_key(self) -> None:
        self.assertFalse(self._use_jev_for({}))

    def test_jev_with_a_key(self) -> None:
        self.assertTrue(self._use_jev_for({"TYPESAFE_API_KEY": "test-key", "JEV_CACHE": _JEV_CACHE}))



def _jev_reads(origin: str, destination: str, mode: str = "not_stated"):
    """A fake Jev: answers the trip-reading questions, fails the item question.

    The failed item call sends the register to its keyword matcher, so these tests
    need no network and no key.
    """

    def call(state, questions, api_key, timeout=3):
        if "origin" not in questions:
            return {"error": "item matching not faked"}
        pick = {"origin": origin, "destination": destination, "mode": mode}
        return {"answers": {name: {"choice": pick[name], "confidence": 0.95} for name in pick}}

    return call


@_NEEDS_REGISTER
class JevReadTest(unittest.TestCase):
    def _answer(self, text: str, call) -> TripReply:
        from citebot import travel_door

        travel_door._travel_modules()
        import jev_match

        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "test-key", "JEV_CACHE": _JEV_CACHE}), mock.patch.object(
            jev_match, "_call_jev", side_effect=call
        ):
            return answer(text)

    def test_country_names_are_read_into_codes(self) -> None:
        reply = self._answer("can I bring cheese from Switzerland to Italy by car", _jev_reads("CH", "IT", "road"))
        self.assertTrue(reply.charge)
        self.assertIn("Route: from CH to IT by road", reply.body)
        self.assertIn('Read from: "can I bring cheese from Switzerland to Italy by car"', reply.body)

    def test_the_fixed_form_skips_jev(self) -> None:
        call = mock.Mock(side_effect=_jev_reads("CH", "IT"))
        reply = self._answer("cheese from CH to IT by road", call)
        self.assertTrue(reply.charge)
        self.assertFalse(any("origin" in c.args[1] for c in call.call_args_list))

    def test_a_destination_outside_the_place_list_is_not_held(self) -> None:
        reply = self._answer("bringing cheese to Japan", _jev_reads("not_stated", "elsewhere"))
        self.assertFalse(reply.charge)
        self.assertIn("not in the travel register's place list", reply.body)

    def test_an_origin_outside_the_place_list_is_said(self) -> None:
        reply = self._answer("cash from Egypt to France by air", _jev_reads("elsewhere", "FR", "air"))
        self.assertTrue(reply.charge)
        self.assertIn("starting point is not in the register's place list", reply.body)

    def test_no_destination_asks_for_one(self) -> None:
        reply = self._answer("cheese", _jev_reads("not_stated", "not_stated"))
        self.assertFalse(reply.charge)
        self.assertIn("Where are you going?", reply.body)

    def test_without_jev_the_old_error_stands(self) -> None:
        reply = self._answer("cheese from Switzerland to Italy", lambda *a, **k: {"error": "down"})
        self.assertFalse(reply.charge)
        self.assertEqual(reply.body, "Unknown place: Switzerland")
