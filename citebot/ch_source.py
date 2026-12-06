"""Split the Fedlex text files already on disk into articles."""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path

from citebot.aliases import CH_ACTS

FEDLEX = Path(r"path\to\local\source")
_FILE = re.compile(r"^SR_(.+)_(\d{4}-\d{2}-\d{2})_de\.txt$")
_ART = re.compile(r"^Art\. (\d+[a-z]?\d*)(?:\s+(.*?))?\s*$")
_STOP = re.compile(r"^Anhang\b")
_STAND = re.compile(r"\(Stand am ([^)]+)\)")
_FOOT = re.compile(r"^\d+\s+(?:Fassung|SR |BBl |AS |Eingefügt|Aufgehoben)\b")
_REPEALED = re.compile(r"^und \d+", re.IGNORECASE)


def fedlex_root() -> Path:
    raw = os.environ.get("FEDLEX_DIR", "").strip()
    return Path(raw) if raw else FEDLEX


def latest_files(fedlex: Path | None = None, today: date | None = None) -> list[tuple[str, str, Path]]:
    """The version in force on `today`, not the newest file on disk.

    SR 952.02 and SR 956.1 have been stored with a consolidation dated
    2027-01-01. That file is skipped until the date arrives. When several
    files are already in force, the latest of those is kept.
    """
    root = fedlex if fedlex is not None else fedlex_root()
    stamp = (today or date.today()).isoformat()
    wanted = set(CH_ACTS)
    best: dict[str, tuple[str, Path]] = {}
    if not root.exists():
        return []
    for path in root.glob("SR_*_de.txt"):
        match = _FILE.match(path.name)
        if not match:
            continue
        sr, version_date = match.group(1), match.group(2)
        if sr not in wanted or version_date > stamp:
            continue
        current = best.get(sr)
        if current is None or version_date > current[0]:
            best[sr] = (version_date, path)
    return [(sr, version_date, path) for sr, (version_date, path) in sorted(best.items())]


_VOM = re.compile(r"^vom\s+(\d{1,2})\.\s*([A-Za-zäÄ]+)\s+(\d{4})")
_MONATE = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7,
    "august": 8, "september": 9, "oktober": 10, "november": 11, "dezember": 12,
}


def enacted(path: Path) -> str:
    """The enactment date ("vom 15. Juni 2018") as YYYY-MM-DD, or "" when the file has none."""
    for line in path.read_text(encoding="utf-8").splitlines():
        found = _VOM.match(line.strip())
        if found:
            day, month, year = found.groups()
            number = _MONATE.get(month.lower())
            if number:
                return f"{year}-{number:02d}-{int(day):02d}"
    return ""


def parse(path: Path) -> tuple[str, str, str, list[tuple[str, str, str]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    stand = ""
    title_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped == "input-de" or re.fullmatch(r"[\d.]+", stripped):
            continue
        found = _STAND.search(stripped)
        if found:
            stand = found.group(1).strip()
        if stripped.startswith("vom ") or stripped.startswith("Die Bundes"):
            break
        title_lines.append(re.sub(r"\d+$", "", stripped).strip())
    title = " ".join(title_lines)
    short = ""
    paren = re.search(r"\(([^)]+)\)\s*$", title)
    if paren:
        short = paren.group(1).split(",")[-1].strip()
    articles: list[tuple[str, str, str]] = []
    current: tuple[str, str, list[str]] | None = None
    previous: int | None = None

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        number, heading, body = current
        kept = [part.strip() for part in body if part.strip() and not _FOOT.match(part.strip())]
        articles.append((number.lower(), heading, " ".join(kept)))
        current = None

    for line in lines:
        stripped = line.strip()
        if _STOP.match(stripped):
            break
        match = _ART.match(stripped)
        if match and (match.group(2) or "").lower().startswith("und "):
            continue
        if match:
            flush()
            number, previous = _peel(match.group(1), previous)
            heading = re.sub(r"\d+$", "", (match.group(2) or "")).strip(" .")
            if _REPEALED.match(heading):
                heading = ""
            current = (number, heading, [])
            continue
        if current is not None:
            current[2].append(line)
    flush()
    return title, short, stand, dedupe(articles)


def dedupe(articles: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """One row per article number. The longer text wins.

    SR 951.311 Art. 126z is emitted twice by the line scan. The short copy
    is dropped.
    """
    best: dict[str, tuple[str, str]] = {}
    order: list[str] = []
    for number, heading, text in articles:
        current = best.get(number)
        if current is None:
            order.append(number)
            best[number] = (heading, text)
            continue
        if len(text) > len(current[1]) or (len(text) == len(current[1]) and len(heading) > len(current[0])):
            best[number] = (heading, text)
    return [(number, best[number][0], best[number][1]) for number in order]


def _peel(raw: str, previous: int | None) -> tuple[str, int]:
    """Footnote digits are glued to the article number in these text files."""
    match = re.fullmatch(r"(\d+)([a-z])?(\d*)", raw)
    if match is None:
        return raw.lower(), previous or 0
    base, letter, extra = match.groups()
    if letter:
        return (base + letter).lower(), int(base)
    splits = [(int(base[:i]), base[:i]) for i in range(1, len(base) + 1)]
    if previous is None:
        for num, art in splits:
            if num == 1:
                return art, num
        return splits[0][1], splits[0][0]
    exact = [item for item in splits if item[0] == previous + 1]
    if exact:
        return exact[0][1], exact[0][0]
    close = [item for item in splits if previous < item[0] <= previous + 8]
    if close:
        close.sort(key=lambda item: item[0])
        return close[0][1], close[0][0]
    later = [item for item in splits if item[0] > previous]
    if later:
        later.sort(key=lambda item: item[0])
        return later[0][1], later[0][0]
    return splits[-1][1], splits[-1][0]
