"""Travel-register door for the citation bot.

``answer`` reads the text after ``/trip``, asks the Travel Bits keyword matcher,
and returns a ``TripReply``. Travel Bits is imported only when a trip is asked.
The paid preview never includes the register text.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_DEFAULT_SRC = r"path\to\local\source"
_DEFAULT_DB = r"path\to\local\source"

_READY = "A travel-register answer is ready."
_NOTHING = (
    "Nothing in the travel register matches this. "
    "The register's silence means unchecked, not allowed."
)
_MEDICINE = "Medicine is not in the travel register. Unchecked, not allowed."
_NEEDS_ORIGIN = (
    "The register holds rules for {item}, and they depend on where the trip starts. "
    "Where are you travelling from? For example: /trip cheese from CH to IT by road"
)
_NEEDS_DESTINATION = (
    "Where are you going? Name the country or city. For example: /trip cheese from CH to IT by road"
)
_PLACE_NOT_HELD = (
    "That destination is not in the travel register's place list (EU and EEA countries, "
    "Switzerland, a few others, and some territories and cities). Unchecked, not allowed."
)
_UNHELD_ORIGIN = (
    "The starting point is not in the register's place list, so rules that turn on "
    "where goods come from were read without it."
)
_NOT_STATED = "not_stated"
_ELSEWHERE = "elsewhere"
_PLACE_FLOOR = 0.6
_CLOSING = (
    "This is the register entry, with its verification status. "
    "It is not a finding that the trip is allowed."
)

_BUCKETS = ("myths", "findings", "provisional", "policy", "historical", "out_of_scope")

_CLAIM_WORD = {
    "myth": "myth",
    "partial_truth": "partial truth",
    "confirmed_law": "confirmed",
    "needs_verification": "unconfirmed",
}

_MODE_MAP = {
    "air": "air",
    "road": "road",
    "sea": "sea",
    "rail": "rail",
    "foot": "foot",
    "car": "road",
    "drive": "road",
    "plane": "air",
    "flight": "air",
    "boat": "sea",
    "ferry": "sea",
    "ship": "sea",
    "train": "rail",
    "walking": "foot",
}

# "contains" is a substring check. Ibuprofen is included because the register
# has no medicine row, and an unmatched medicine question must not read as allowed.
_MEDICINE_MARKERS = ("medicine", "medication", "prescription", "controlled substance", "ibuprofen")

_FROM_TO = re.compile(
    r"^(?P<what>.+?)\s+from\s+(?P<origin>\S+)\s+to\s+(?P<dest>\S+)$",
    re.IGNORECASE,
)
_TO_ONLY = re.compile(r"^(?P<what>.+?)\s+to\s+(?P<dest>\S+)$", re.IGNORECASE)


@dataclass(frozen=True)
class TripReply:
    charge: bool
    preview: str
    body: str
    # Free preview, one dict per matched rule: name, jurisdiction, source, status, scope,
    # covers. Never the rule's content or a verdict.
    entries: tuple[dict, ...] = ()
    route: str = ""
    # For the paid card: the wording Jev read the trip from, a note on the route, the date.
    read_from: str = ""
    note: str = ""
    on_date: str = ""


@dataclass(frozen=True)
class _Parsed:
    what: str
    origin: str | None
    destination: str
    mode_token: str | None
    via: tuple[str, ...]
    read: bool = False
    unheld_origin: bool = False


def answer(text: str) -> TripReply:
    """Answer one ``/trip`` argument.

    The fixed form "X from CH to IT by road" is read in code. Anything else is read
    by Jev when TYPESAFE_API_KEY is set: origin, destination and mode are picked from
    the register's own place list, so "from Switzerland" or "to Venice" work.
    """
    try:
        places, travel_lookup = _travel_modules()
    except ImportError:
        return _free("The travel register is not available.")

    parsed = _parse(text)
    problem = parsed if isinstance(parsed, str) else _problem(places, parsed)
    if problem:
        # An empty message never reaches Jev.
        read = _jev_read(text, places) if text.strip() else None
        if read is None:
            return _free(problem)
        if isinstance(read, str):
            return _free(read)
        parsed = read

    mode, _mode_error = _mode(parsed.mode_token)
    db_path = os.environ.get("TRAVEL_DB") or _DEFAULT_DB
    if not Path(db_path).is_file():
        return _free("The travel register database is missing.")

    trip = places.resolve_trip(parsed.origin, parsed.destination, mode, parsed.via)
    on_date = date.today().isoformat()
    con = sqlite3.connect(db_path)
    try:
        # Jev picks which register item the trip is about when a key is set. Without one,
        # or when the call fails, the register falls back to its keyword matcher.
        # The register's own matcher calls Jev too; it is counted here, and over the cap it
        # runs on keywords alone, as it does when Jev is down.
        result = travel_lookup.lookup(parsed.what, trip, on_date, con, use_jev=_jev_on() and take_jev_call())
    finally:
        con.close()

    if _chargeable(result):
        body = _render(parsed, mode, on_date, result)
        return TripReply(
            True, _READY, body, _entries(places, result), _route_short(parsed, mode),
            read_from=parsed.what if parsed.read else "",
            note=_UNHELD_ORIGIN if parsed.unheld_origin else "",
            on_date=on_date,
        )
    if _is_medicine(text):
        return _free(_MEDICINE)
    if parsed.origin is None and not parsed.unheld_origin and result.get("matched_items"):
        # The item is held, but its rules turn on where the trip starts.
        name = result["matched_items"][0][1]
        return _free(_NEEDS_ORIGIN.format(item=name))
    return _free(_NOTHING)


def trip_probability(text: str) -> float | None:
    """How likely a plain message is a travel question rather than a law question.

    None means Jev was not asked or did not answer; the caller keeps its default.
    """
    if not text.strip() or not _jev_on():
        return None
    try:
        _travel_modules()
        import jev_match
    except ImportError:
        return None
    api_key = jev_match._load_api_key()
    if not api_key:
        return None
    question = {
        "type": "noul",
        "instructions": (
            "Is `message` about a trip: what a traveller may bring, carry or do when crossing a "
            "border, flying, or staying in a country? It counts whether it is asked as a "
            "question or just describes the trip and what they are taking. Examples are food, "
            "cash, pets, drones, souvenirs, plants, weapons, or local rules such as noise at night."
        ),
        "criteria": {
            "true": (
                "A traveller asking about, or describing, a trip and what they may bring, carry "
                "or do on it or in a country."
            ),
            "false": (
                "Anything else, including what EU or Swiss law requires of a business or a "
                "financial firm: data protection, anti-money-laundering duties, payments, "
                "crypto-assets, investment services, licences."
            ),
        },
    }
    if not take_jev_call():
        return None  # Over today's Jev cap: as if Jev did not answer, so law search keeps it.
    response = jev_match._call_jev({"message": text}, {"is_trip": question}, api_key)
    answers = response.get("answers") if isinstance(response, dict) else None
    if not answers or "is_trip" not in answers:
        return None
    return answers["is_trip"].get("noul")


def _problem(places, parsed: _Parsed) -> str | None:
    _mode_value, mode_error = _mode(parsed.mode_token)
    return mode_error or _unknown_place(places, parsed)


def take_jev_call() -> bool:
    """Count one Jev call against today's cap (citebot.jev). The travel register calls Jev
    through the travel register's jev_match, so its calls are counted here, before they are made."""
    from citebot.jev import take_call

    return take_call()


def _jev_on() -> bool:
    return bool(os.environ.get("TYPESAFE_API_KEY", "").strip())


def _jev_read(text: str, places) -> _Parsed | str | None:
    """Origin, destination and mode from free wording, as Choices over held places.

    None means Jev was not asked or did not answer; the caller keeps its own error.
    Below the confidence floor a place counts as not stated.
    """
    if not _jev_on():
        return None
    try:
        import jev_match
    except ImportError:
        return None
    api_key = jev_match._load_api_key()
    if not api_key:
        return None
    held = _place_options(places)
    held[_ELSEWHERE] = "a place that is named in the message but is not any of the places above"
    held[_NOT_STATED] = "not stated in the message"
    modes = {mode: f"travelling by {mode}" for mode in places.MODES}
    modes[_NOT_STATED] = "the message does not say how they travel"
    questions = {
        "origin": {
            "type": "choice",
            "instructions": "Where does the trip in `message` start? A city or region counts "
                            "as the country or territory it is in, unless that city is listed "
                            "itself. Pick 'not stated' if the message does not say.",
            "criteria": held,
        },
        "destination": {
            "type": "choice",
            "instructions": "Where is the traveller going, or which place is the question "
                            "about, in `message`? A city or region counts as the country or "
                            "territory it is in, unless that city is listed itself. Pick "
                            "'not stated' if the message names no destination.",
            "criteria": held,
        },
        "mode": {
            "type": "choice",
            "instructions": "How does the traveller in `message` travel? Driving or a car is "
                            "road, flying is air, a train is rail, a ferry or boat is sea.",
            "criteria": modes,
        },
    }
    if not take_jev_call():
        return None  # Over today's Jev cap: the keyword parser's reading stands.
    response = jev_match._call_jev({"message": text}, questions, api_key)
    answers = response.get("answers") if isinstance(response, dict) else None
    if not answers:
        return None
    origin = _picked(answers.get("origin"))
    destination = _picked(answers.get("destination"))
    mode = _picked(answers.get("mode"))
    if destination == _ELSEWHERE:
        return _PLACE_NOT_HELD
    if destination is None:
        return _NEEDS_DESTINATION
    unheld_origin = origin == _ELSEWHERE
    if unheld_origin:
        origin = None
    return _Parsed(
        " ".join(text.split()), origin, destination, mode, (), read=True, unheld_origin=unheld_origin
    )


def _picked(answer: dict | None) -> str | None:
    if not answer:
        return None
    choice = answer.get("choice")
    if choice in (None, _NOT_STATED) or answer.get("confidence", 0.0) < _PLACE_FLOOR:
        return None
    return choice


def _place_options(places) -> dict[str, str]:
    options = {}
    for row in places.COUNTRIES:
        options[row[0]] = f"{row[1]} ({row[0]})"
    for row in places.TERRITORIES:
        options[row[0]] = f"{row[1]}, a territory of {row[2]}"
    for row in places.ZONES:
        options[row[0]] = f"{row[1]} ({row[3]})"
    return options


def _free(body: str) -> TripReply:
    return TripReply(False, body, body)


def _travel_modules():
    src = os.environ.get("TRAVEL_SRC") or _DEFAULT_SRC
    if src not in sys.path:
        sys.path.insert(0, src)
    import lookup
    import places

    return places, lookup


def register_available() -> bool:
    """True when the private travel register can be imported (it is not part of the public repo)."""
    try:
        _travel_modules()
    except ImportError:
        return False
    return True


def _parse(text: str) -> _Parsed | str:
    raw = " ".join((text or "").split())
    if not raw:
        return "The trip text is empty."

    via: tuple[str, ...] = ()
    via_match = re.search(r"^(?P<head>.*)\s+via\s+(?P<via>.+)$", raw, re.IGNORECASE)
    if via_match:
        raw = via_match.group("head").strip()
        via = tuple(part.strip() for part in via_match.group("via").split(",") if part.strip())
        if not via:
            return "Unknown place: via"

    mode_token = None
    mode_match = re.search(r"^(?P<head>.*)\s+by\s+(?P<mode>\S+)$", raw, re.IGNORECASE)
    if mode_match:
        raw = mode_match.group("head").strip()
        mode_token = mode_match.group("mode")

    found = _FROM_TO.match(raw)
    if found:
        origin = found.group("origin")
        dest = found.group("dest")
    else:
        found = _TO_ONLY.match(raw)
        if found is None:
            return "Could not read the trip. Say what you are carrying, and where you are going."
        origin = None
        dest = found.group("dest")

    what = found.group("what").strip()
    if not what:
        return "Could not read what the trip is about."
    return _Parsed(what, origin, dest, mode_token, via)


def _mode(token: str | None) -> tuple[str | None, str | None]:
    if token is None:
        return None, None
    mapped = _MODE_MAP.get(token.lower())
    if mapped is None:
        return None, f"Unknown mode: {token}"
    return mapped, None


def _unknown_place(places, parsed: _Parsed) -> str | None:
    tokens = [token for token in (parsed.origin, parsed.destination, *parsed.via) if token]
    for token in tokens:
        try:
            places.place(token)
        except places.UnknownPlace:
            return f"Unknown place: {token}"
    return None


def _is_medicine(text: str) -> bool:
    folded = " ".join(text.lower().split())
    return any(marker in folded for marker in _MEDICINE_MARKERS)


_SOURCE_KIND = {"airline": "airline policy", "operator": "operator policy", "industry": "industry guidance"}


def _entries(places, result: dict) -> tuple[dict, ...]:
    """One dict per matched rule.

    name, jurisdiction, source, status, scope and covers are what the free preview may
    show: which rule, from where, how well checked, what it is about. label and
    details are the paid answer: what the register records for this trip."""
    entries: list[dict] = []
    claim = result.get("claim_hit")
    if claim:
        entries.append({
            "name": "Claim check: " + _text(claim.get("claim_text")).rstrip("."),
            "jurisdiction": "",
            "source": "Travel register claim check",
            "status": "",
            "scope": "",
            "covers": "Whether this commonly repeated claim has a legal basis.",
            "label": "Claim",
            "details": [d for d in (
                _CLAIM_WORD.get(_text(claim.get("claim_status")), _text(claim.get("claim_status")).replace("_", " ")).capitalize(),
                _text(claim.get("note")),
            ) if d],
        })
    seen: dict[tuple, dict] = {}
    for bucket in ("findings", "provisional", "myths", "policy", "out_of_scope", "historical"):
        for rule in result.get(bucket) or []:
            name = _text(rule.get("item_name")) or "item"
            jurisdiction = _place_name(places, _text(rule.get("jurisdiction")))
            source = _text(rule.get("amending_act"))
            if bucket == "myths":
                # A myth has no statute behind it; saying so would be the verdict.
                source = "Travel register"
            elif not source:
                kind = _text(rule.get("source_kind"))
                if kind and kind != "law":
                    source = _SOURCE_KIND.get(kind, kind.replace("_", " "))
                else:
                    source = (_text(rule.get("instrument_type")) or "law").replace("_", " ")
            key = (name, jurisdiction, source)
            scope = ""
            if bucket == "out_of_scope":
                scope = "exemption recorded for this route"
            elif bucket == "historical":
                scope = "no longer in force"
            elif "live" in _text(rule.get("scope_note")).lower():
                scope = "depends on where you live"
            elif _text(rule.get("scope_note")):
                scope = "has a scope condition"
            details = _details(bucket, rule)
            if key in seen:
                if scope and scope not in seen[key]["scope"]:
                    seen[key]["scope"] = scope
                seen[key]["details"] += [d for d in details if d not in seen[key]["details"]]
                continue
            status = _text(rule.get("verification_status"))
            checked = _text(rule.get("last_verified_at"))
            entry = {
                "name": name[:1].upper() + name[1:],
                "jurisdiction": jurisdiction,
                "source": source,
                "status": f"verified {checked}" if status == "verified" and checked else
                          ("verified" if status == "verified" else "unconfirmed"),
                "scope": scope,
                "covers": f"Covers {name[:1].lower() + name[1:]}, on this route.",
                "label": _LABELS[bucket],
                "details": details,
            }
            seen[key] = entry
            entries.append(entry)
    return tuple(entries)


_LABELS = {
    "findings": "Verified rule",
    "provisional": "Unconfirmed rule",
    "myths": "Myth",
    "policy": "Not law",
    "out_of_scope": "Out of scope for this trip",
    "historical": "No longer in force",
}


def _details(bucket: str, rule: dict) -> list[str]:
    """What the register records for this rule on this trip: the paid part."""
    parts: list[str] = []
    if bucket == "myths":
        parts.append("No statute for this")
    if bucket == "historical" and _text(rule.get("status")):
        parts.append(f"Status: {_text(rule.get('status'))}")
    if bucket == "findings":
        limit = _limit_text(rule)
        if limit:
            parts.append(f"Limit: {limit}")
    if bucket == "provisional":
        parts += [_text(rule.get("verified_against")), _text(rule.get("stale_note"))]
    if bucket in ("findings", "myths", "policy", "historical"):
        parts.append(_text(rule.get("note")))
    parts.append(_text(rule.get("scope_note")))
    return [part.rstrip(".") + "." for part in parts if part]


def _place_name(places, code: str) -> str:
    if not code:
        return ""
    if code.lower() == "eu":
        return "EU"
    try:
        return places.place(code.upper()).name
    except Exception:  # noqa: BLE001 - an unknown code just shows as given
        return code.upper()


def _route_short(parsed: _Parsed, mode: str | None) -> str:
    if parsed.origin:
        route = f"{parsed.origin} → {parsed.destination}"
    else:
        route = f"to {parsed.destination}"
    if mode:
        route += f" by {mode}"
    return route


def _chargeable(result: dict) -> bool:
    if result.get("claim_hit"):
        return True
    return any(result.get(key) for key in _BUCKETS)


def _render(parsed: _Parsed, mode: str | None, on_date: str, result: dict) -> str:
    lines = [_route(parsed, mode, on_date)]
    claim = result.get("claim_hit")
    if claim:
        status = claim.get("claim_status") or ""
        word = _CLAIM_WORD.get(status, status.replace("_", " "))
        lines.append(_line("CLAIM", [word, claim.get("note") or ""]))
    for rule in result.get("findings") or []:
        lines.append(_line("VERIFIED", _verified_parts(rule)))
    for rule in result.get("myths") or []:
        lines.append(_line("MYTH", _myth_parts(rule)))
    for rule in result.get("provisional") or []:
        lines.append(_line("UNCONFIRMED", _provisional_parts(rule)))
    for rule in result.get("policy") or []:
        lines.append(_line("NOT LAW", _policy_parts(rule)))
    for rule in result.get("out_of_scope") or []:
        lines.append(_line("OUT OF SCOPE", _scope_parts(rule)))
    for rule in result.get("historical") or []:
        lines.append(_line("HISTORICAL", _historical_parts(rule)))
    lines.append(_CLOSING)
    return "\n".join(line for line in lines if line)


def _route(parsed: _Parsed, mode: str | None, on_date: str) -> str:
    bits = [] if parsed.read else [parsed.what]
    if parsed.origin:
        bits.append(f"from {parsed.origin}")
    bits.append(f"to {parsed.destination}")
    if mode:
        bits.append(f"by {mode}")
    if parsed.via:
        bits.append("via " + ", ".join(parsed.via))
    route = "Route: " + " ".join(bits) + f" on {on_date}"
    if parsed.read:
        route += f'\nRead from: "{parsed.what}"'
    if parsed.unheld_origin:
        route += "\n" + _UNHELD_ORIGIN
    return route


def _verified_parts(rule: dict) -> list[str]:
    parts = [_text(rule.get("item_name")) or "item"]
    level = _text(rule.get("jurisdiction_level"))
    code = _text(rule.get("jurisdiction"))
    if level and code and level.lower() != code.lower():
        parts.append(f"{level} ({code})")
    elif code or level:
        parts.append(code or level)
    citation = _text(rule.get("amending_act")) or _text(rule.get("instrument_type"))
    if citation:
        parts.append(citation)
    limit = _limit_text(rule)
    if limit:
        parts.append(f"limit {limit}")
    note = _text(rule.get("note"))
    if note:
        parts.append(note)
    verified = _text(rule.get("last_verified_at"))
    if verified:
        parts.append(f"verified {verified}")
    return parts


def _myth_parts(rule: dict) -> list[str]:
    parts = ["Myth. No statute for this", _text(rule.get("item_name")) or "item"]
    note = _text(rule.get("note"))
    if note:
        parts.append(note)
    return parts


def _provisional_parts(rule: dict) -> list[str]:
    parts = [_text(rule.get("item_name")) or "item"]
    checked = _text(rule.get("verified_against"))
    stale = _text(rule.get("stale_note"))
    if checked:
        parts.append(checked)
    if stale:
        parts.append(stale)
    return parts


def _policy_parts(rule: dict) -> list[str]:
    item = _text(rule.get("item_name")) or "item"
    kind = _text(rule.get("source_kind")).replace("_", " ")
    parts = [f"{item} ({kind})" if kind else item]
    note = _text(rule.get("note"))
    if note:
        parts.append(note)
    return parts


def _scope_parts(rule: dict) -> list[str]:
    parts = [_text(rule.get("item_name")) or "item"]
    note = _text(rule.get("scope_note"))
    if note:
        parts.append(note)
    return parts


def _historical_parts(rule: dict) -> list[str]:
    parts = [_text(rule.get("item_name")) or "item"]
    status = _text(rule.get("status"))
    if status:
        parts.append(status)
    note = _text(rule.get("note"))
    if note:
        parts.append(note)
    return parts


def _limit_text(rule: dict) -> str:
    parts: list[str] = []
    quantity = rule.get("quantity_limit")
    if quantity is not None:
        unit = _text(rule.get("quantity_unit"))
        shown = f"{quantity:g}" if isinstance(quantity, (int, float)) else str(quantity)
        parts.append(f"{shown} {unit}".strip())
    for lim in rule.get("limits") or []:
        amount = lim.get("quantity")
        shown = f"{amount:g}" if isinstance(amount, (int, float)) else _text(amount)
        piece = " ".join(
            bit for bit in (shown, _text(lim.get("unit")), _text(lim.get("label"))) if bit
        )
        if piece:
            parts.append(piece)
    return "; ".join(parts)


def _line(label: str, parts: list[str]) -> str:
    sentence = _sentence(parts)
    if not sentence:
        return ""
    return f"{label}: {sentence}"


def _sentence(parts: list[str]) -> str:
    cleaned: list[str] = []
    for part in parts:
        text = _text(part).rstrip(".").strip()
        if text:
            cleaned.append(text)
    if not cleaned:
        return ""
    return ". ".join(cleaned) + "."


def _text(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()
