"""Build the pack, cite one article, name articles in a file, or answer a trip.

    python -m citebot build
    python -m citebot cite GDPR 17
    python -m citebot file notes.txt
    python -m citebot trip cheese from CH to IT by road
    python -m citebot serve
    python -m citebot mcp
    python -m citebot key create --name agent
    python -m citebot webhook set | info | delete
    python -m citebot refund <order id>
    python -m citebot stats [days]
    python -m citebot collect
    python -m citebot poll --seconds 55
    python -m citebot ingest --list
    python -m citebot ingest <converter> [--fetch] [--only <native_id>] [--raw DIR] [--akn DIR]
                                         [--allow-unchecked-licence]
    python -m citebot pack [--akn DIR ...] [--out PATH] [--strict] [--include-unsold]
                           [--allow-unchecked-licence]
    python -m citebot jev-usage [--days N]
    python -m citebot update [--jur ch] [--no-swap]
    python -m citebot rollback
    python -m citebot concepts suggest <concept_id> [--jur gb] [--pack PATH]
    python -m citebot concepts review [--accept KEY|N ...] [--reject KEY|N ...]

concepts suggest asks BM25 and Jev for held articles on a concept and saves them to
citebot/concept_members.json as unverified (CONCEPT_MEMBERS points elsewhere). concepts
review lists the unverified members; --accept marks one verified by blockchain-lugano
today, --reject removes it for good. Without flags, on a terminal, it asks for each one.

pack leaves out text under licences with commercial_ok=0 (not sold; Turkey for now) and
lists it. --include-unsold keeps it for demo and test builds: the pack is then marked
unpublishable and can never pass --strict. --strict checks required instruments, ages,
licence terms, duplicate eIds, empty texts and the unpublishable mark, exits non-zero
with the list if any fails, and writes meta strict=1 when all pass; outside demo mode
the bot, the API and MCP only serve a pack with strict=1.

--allow-unchecked-licence is for local testing only. The ingest writes to
data/akn-unchecked (never the tracked data/akn), and the pack is marked unpublishable:
the bot, the API and MCP refuse to start on it unless ONFILE_DEMO=1.
"""

from __future__ import annotations

import sys
from pathlib import Path

from citebot.core import cite_query, match_text, render_named, render_result, trip
from citebot.envfile import load_env
from citebot.pack import build, pack_path


def main() -> None:
    load_env()
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return
    if argv[0] == "build":
        eu_count, ch_count = build()
        print(f"Pack {pack_path()}")
        print(f"EU articles {eu_count}")
        print(f"Swiss articles {ch_count}")
        return
    if argv[0] == "ingest":
        raise SystemExit(_ingest(argv[1:]))
    if argv[0] == "pack":
        raise SystemExit(_pack(argv[1:]))
    if argv[0] == "jev-usage":
        # Daily Jev usage, counts only (data/jev_cache.db).
        from citebot.jev import daily_cap, token_usage, usage

        days = int(_option(argv, "--days") or 14)
        spent = {row[0]: row for row in token_usage(days)}
        print(f"day\tcalls\tcache hits\trefused at cap ({daily_cap()}/day)\tinput tokens (reported+estimated)\test. cost USD")
        for day, calls, hits, capped in usage(days):
            _d, _c, tokens, est, cost = spent.get(day, (day, 0, 0, 0, 0.0))
            print(f"{day}\t{calls}\t{hits}\t{capped}\t{tokens}+{est}\t{cost:.6f}")
        return
    if argv[0] == "cite":
        from citebot.pack import UnpublishablePack, require_publishable

        try:
            require_publishable()
        except UnpublishablePack as error:
            print(str(error), file=sys.stderr)
            raise SystemExit(2) from None
        item = cite_query(" ".join(argv[1:]))
        if item is None:
            print("Not held.")
            return
        print(render_named(item))
        return
    if argv[0] == "file":
        text = Path(argv[1]).read_text(encoding="utf-8")
        print(render_result(match_text(text)))
        return
    if argv[0] == "trip":
        reply = trip(" ".join(sys.argv[2:]))
        print("CHARGE" if reply.charge else "FREE")
        print(reply.body)
        return
    if argv[0] == "serve":
        from citebot.api import main as serve

        serve()
        return
    if argv[0] == "mcp":
        from citebot.mcp_server import main as mcp_main

        mcp_main()
        return
    if argv[0] == "key":
        _key(argv[1:])
        return
    if argv[0] == "poll":
        from citebot.bot import poll_window

        seconds = float(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 55.0
        poll_window(seconds)
        return
    if argv[0] == "collect":
        from citebot.bot import collect_once

        collect_once()
        return
    if argv[0] == "webhook":
        _webhook(argv[1:])
        return
    if argv[0] == "refund":
        # Operator refund of a Stars payment, after a /paysupport request: refund <order id>
        if len(argv) < 2:
            raise SystemExit("python -m citebot refund <order id>")
        from citebot.bot import refund_order

        print(refund_order(argv[1]))
        return
    if argv[0] == "stats":
        # Sales, use and unanswered questions: stats [days]
        from citebot.bot import _init_orders
        from citebot.usage import report

        _init_orders()
        print(report(int(argv[1]) if len(argv) > 1 else 30))
        return
    if argv[0] == "concepts":
        raise SystemExit(_concepts(argv[1:]))
    if argv[0] == "update":
        raise SystemExit(_update(argv[1:]))
    if argv[0] == "rollback":
        raise SystemExit(_rollback())
    print(__doc__)


def _concepts(argv: list[str]) -> int:
    from citebot import concepts

    action = argv[0] if argv else ""
    if action == "suggest":
        if len(argv) < 2 or argv[1].startswith("--"):
            print("Name a concept: python -m citebot concepts suggest <concept_id> [--jur gb]", file=sys.stderr)
            return 2
        from citebot.pack import connect

        pack = _option(argv, "--pack")
        con = connect(Path(pack) if pack else None)
        try:
            added, message = concepts.suggest(argv[1], con, jurisdiction=_option(argv, "--jur"))
        finally:
            con.close()
        for member in added:
            print(f"{member.confidence:.2f}	{member.key}")
        print(message)
        return 0
    if action == "review":
        pending = concepts.unverified()
        accept = [_member_key(value, pending) for value in _options(argv, "--accept")]
        reject = [_member_key(value, pending) for value in _options(argv, "--reject")]
        if accept or reject:
            done = concepts.accept(accept) if accept else []
            gone = concepts.reject(reject) if reject else []
            print(f"Accepted {len(done)}, rejected {len(gone)}.")
            return 0
        if not pending:
            print("No unverified members.")
            return 0
        for number, member in enumerate(pending, 1):
            print(f"{number}. {member.key}  {member.role}  {member.method}  {member.confidence:.2f}")
            print(f"   {member.note}")
        print("Accept or reject with --accept N / --reject N (numbers above, or the key).")
        if not sys.stdin.isatty():
            return 0
        accept, reject = [], []
        for number, member in enumerate(pending, 1):
            try:
                answer = input(f"{number}. {member.key} [a]ccept / [r]eject / [s]kip / [q]uit? ").strip().lower()
            except EOFError:
                break
            if answer.startswith("q"):
                break
            if answer.startswith("a"):
                accept.append(member.key)
            elif answer.startswith("r"):
                reject.append(member.key)
        done = concepts.accept(accept) if accept else []
        gone = concepts.reject(reject) if reject else []
        print(f"Accepted {len(done)}, rejected {len(gone)}.")
        return 0
    print(__doc__)
    return 2


def _update(argv: list[str]) -> int:
    """Fetch, rebuild pack.next.db, check it strictly, write the diff report, swap on success."""
    from citebot import update

    result = update.run(jurisdiction=_option(argv, "--jur"), do_swap="--no-swap" not in argv)
    for line in result.messages:
        print(line)
    if result.problems:
        print(f"Strict: FAILED ({len(result.problems)} problem(s)):", file=sys.stderr)
        for line in result.problems:
            print(f"  - {line}", file=sys.stderr)
    print(f"Report {result.report}")
    if result.swapped:
        print("pack.next.db is now pack.db; the previous pack was kept as a dated copy.")
    elif result.passed:
        print("Strict passed; pack.db was not replaced" + (" (no changes)." if result.diff.empty else "."))
    return 0 if result.passed else 1


def _rollback() -> int:
    from citebot import update
    from citebot.pack import DEFAULT_PACK

    try:
        restored, passed = update.rollback(DEFAULT_PACK.parent)
    except FileNotFoundError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(f"Restored {restored.name} as pack.db; the pack it replaced is {update.ROLLED_BACK}.")
    if not passed:
        print("Warning: the restored pack has no meta strict=1, so the bot, API and MCP refuse it "
              "unless ONFILE_DEMO=1.")
    return 0


def _member_key(value: str, pending: list) -> str:
    """A key as listed by review, or its number in that list."""
    if value.isdigit():
        index = int(value) - 1
        if not 0 <= index < len(pending):
            raise SystemExit(f"No unverified member {value}.")
        return pending[index].key
    if value not in {member.key for member in pending}:
        raise SystemExit(f"No unverified member {value}.")
    return value


def _webhook(argv: list[str]) -> None:
    import os

    from citebot.bot import delete_webhook, set_webhook, webhook_info

    action = argv[0] if argv else "info"
    if action == "set":
        base = os.environ.get("TELEGRAM_WEBHOOK_BASE", "").rstrip("/")
        secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
        if not base.startswith("https://") or len(secret) < 16:
            raise SystemExit("Set TELEGRAM_WEBHOOK_BASE (https://...) and TELEGRAM_WEBHOOK_SECRET (16+ characters).")
        set_webhook(f"{base}/telegram/{secret}", secret)
        print("Webhook set.")
        return
    if action == "delete":
        delete_webhook()
        print("Webhook deleted. Polling with python -m citebot.bot works again.")
        return
    info = webhook_info().get("result", {})
    url = info.get("url") or ""
    # The URL carries the secret. Print only the host.
    shown = url.split("/telegram/")[0] + "/telegram/..." if url else "(none)"
    print(f"url {shown}")
    print(f"pending {info.get('pending_update_count', 0)}")
    if info.get("last_error_message"):
        print(f"last error {info['last_error_message']}")


def _option(argv: list[str], name: str) -> str | None:
    if name not in argv:
        return None
    index = argv.index(name)
    if index + 1 >= len(argv):
        raise SystemExit(f"{name} needs a value.")
    return argv[index + 1]


def _options(argv: list[str], name: str) -> list[str]:
    values = []
    for index, value in enumerate(argv):
        if value == name:
            if index + 1 >= len(argv):
                raise SystemExit(f"{name} needs a value.")
            values.append(argv[index + 1])
    return values


def _ingest(argv: list[str]) -> int:
    from citebot.ingest.registry import LicenceError, check_licence, converters
    from citebot.ingest.run import (
        AKN_ROOT,
        RAW_ROOT,
        UNCHECKED_AKN_ROOT,
        OfflineOnly,
        UncheckedIntoTracked,
        ingest,
    )

    table = converters()
    if not argv or argv[0] == "--list":
        for name, cls in table.items():
            try:
                check_licence(cls.licence_id)
                status = "ok"
            except LicenceError as error:
                status = f"refused: {error}"
            print(f"{name}\t{cls.jurisdiction}\t{cls.licence_id}\t{status}\t{cls.description}")
        return 0
    name = argv[0]
    unchecked = "--allow-unchecked-licence" in argv
    raw = Path(_option(argv, "--raw") or RAW_ROOT)
    akn = Path(_option(argv, "--akn") or (UNCHECKED_AKN_ROOT if unchecked else AKN_ROOT))
    try:
        entries = ingest(name, fetch="--fetch" in argv, only=_option(argv, "--only"), raw_root=raw, akn_root=akn,
                         offline="--offline" in argv, allow_unchecked_licence=unchecked)
    except (LicenceError, OfflineOnly, UncheckedIntoTracked) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    except KeyError as error:
        print(str(error).strip("'\""), file=sys.stderr)
        return 2
    for entry in entries:
        print(f"{entry['expr_uri']}\t{entry['path']}\t{entry['content_hash'][:12]}")
    for message in getattr(ingest, "messages", []):
        print(message)
    if any(entry.get("unchecked_licence") for entry in entries):
        print("Licence terms not checked: local testing only. A pack built from this is unpublishable.")
    print(f"{len(entries)} expression(s) written to {akn}")
    return 0


def _pack(argv: list[str]) -> int:
    from citebot.ingest.registry import is_test_licence, load_licences
    from citebot.ingest.run import AKN_ROOT, load_all, load_edges, manifest
    from citebot.pack import DEFAULT_PACK

    roots = [Path(value) for value in _options(argv, "--akn")] or [AKN_ROOT]
    default_out = DEFAULT_PACK.with_name("pack.next.db")
    out = Path(_option(argv, "--out") or default_out)
    if out.resolve() == DEFAULT_PACK.resolve():
        print("Refused: pack never writes the live data/pack.db. Use --out.", file=sys.stderr)
        return 2
    entries = []
    for akn in roots:
        found = manifest(akn)
        if not found:
            print(f"Refused: no manifest in {akn}. Run ingest first.", file=sys.stderr)
            return 2
        entries.extend(found)
    licences = load_licences()
    if _option(argv, "--out") is None and any(is_test_licence(e["licence_id"], licences) for e in entries):
        # data/pack.next.db is only rebuilt from real sources; fixtures go to an explicit --out.
        shown = ", ".join(str(akn) for akn in roots)
        print(f"Refused: {shown} holds test fixtures. Pass --out to build somewhere other than {default_out}.",
              file=sys.stderr)
        return 2
    records = [record for akn in roots for record in load_all(akn)]
    edges = [edge for akn in roots for edge in load_edges(akn)]
    return build_pack(records, edges, out, strict="--strict" in argv, include_unsold="--include-unsold" in argv,
                      allow_unchecked="--allow-unchecked-licence" in argv)


def build_pack(records, edges, out: Path, strict: bool = False, include_unsold: bool = False,
               allow_unchecked: bool = False) -> int:
    """Build, list what was left out, and (with strict) check and stamp. Returns the exit code."""
    from citebot import strict as strict_check
    from citebot.pack import UncheckedLicence, build_from, is_unpublishable

    if strict:
        problems = strict_check.check_records(records)
        if problems:
            _print_problems(out, problems)
            return 1
    try:
        count = build_from(records, out, edges=edges, allow_unchecked=allow_unchecked, include_unsold=include_unsold)
    except UncheckedLicence as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    print(f"Pack {out}")
    import sqlite3

    con = sqlite3.connect(out)
    kept_edges = con.execute("select count(*) from provision_edges").fetchone()[0]
    con.close()
    print(f"Provisions {count} from {len(records) - len(build_from.left_out)} expression(s), {kept_edges} reference edge(s)")
    if build_from.left_out:
        print(f"Left out (licence not sold; --include-unsold keeps it): {len(build_from.left_out)} expression(s)")
        for expr, licence, provisions in build_from.left_out:
            print(f"  {expr} ({licence}, {provisions} provisions)")
    if is_unpublishable(out):
        print("Marked unpublishable: the bot, API and MCP refuse it unless ONFILE_DEMO=1.")
    if not strict:
        return 0
    report = strict_check.check(out)
    for line in report.skipped:
        print(f"Strict, skipped: {line}")
    if not report.passed:
        _print_problems(out, report.problems)
        return 1
    strict_check.stamp(out)
    print("Strict: passed. meta strict=1 written.")
    return 0


def _print_problems(out: Path, problems: list[str]) -> None:
    print(f"Strict: FAILED for {out} ({len(problems)} problem(s)):", file=sys.stderr)
    for line in problems:
        print(f"  - {line}", file=sys.stderr)


def _key(argv: list[str]) -> None:
    from citebot.billing import create_key, grant_demo_credit, list_keys
    from citebot.pricing import format_usd
    from citebot.x402pay import mode

    if not argv or argv[0] in {"-h", "--help"}:
        print("python -m citebot key create --name NAME")
        print("python -m citebot key list")
        print("python -m citebot key credit --prefix PREFIX --usd AMOUNT")
        return
    if argv[0] == "create":
        name = "key"
        if "--name" in argv:
            name = argv[argv.index("--name") + 1]
        _key_row, token = create_key(name)
        print(token)
        return
    if argv[0] == "list":
        for item in list_keys():
            print(f"{item.prefix}\t{item.name}\t{format_usd(item.balance_micro)}\tfree {item.free_remaining}")
        return
    if argv[0] == "credit":
        if mode() != "demo":
            raise SystemExit("Demo credit is refused unless X402_MODE=demo.")
        prefix = argv[argv.index("--prefix") + 1]
        usd = argv[argv.index("--usd") + 1]
        micro = int(round(float(usd) * 1_000_000))
        matched = [item for item in list_keys() if item.prefix == prefix or item.id == prefix]
        if len(matched) != 1:
            raise SystemExit("Name one key by its printed prefix.")
        balance = grant_demo_credit(matched[0], micro)
        print(format_usd(balance))
        return
    print("Unknown key command.")


if __name__ == "__main__":
    main()
