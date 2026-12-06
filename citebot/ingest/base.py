"""The converter contract and polite fetching.

fetch() is the only place a converter may touch the network. convert() turns raw
files into model objects and runs with sockets disabled (see no_network).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

from citebot.model import Expression, Provision, Work

Converted = tuple[Work, Expression, list[Provision]]

DEFAULT_INTERVAL = 1.0  # seconds between requests to one site, unless the site asks for more
RETRIES = 4
BACKOFF = 2.0


class Converter:
    """Subclass per source. Set name, jurisdiction and licence_id."""

    name: str = ""
    jurisdiction: str = ""
    licence_id: str = ""
    # A site's published limit, if stricter than one request per second.
    min_interval: float = DEFAULT_INTERVAL
    description: str = ""

    def fetch(self, raw_dir: Path) -> list[Path]:
        """Download raw files under raw_dir. The only method allowed to use the network."""
        raise NotImplementedError

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        """Raw files to (Work, Expression, [Provision]). No network."""
        raise NotImplementedError

    # True for a converter that reads local files and must be asked for with --offline.
    offline_only: bool = False
    # Lines the converter wants the operator to read (printed by the CLI).
    messages: list[str]

    # Cross-references found while converting, for later concept work: dicts with the
    # keys in pack.EDGE_COLUMNS.
    edges: list[dict]

    # Versions fetch() saw that apply from a later date (not ingested yet): dicts with
    # jurisdiction, native_id, date and source, for the update report.
    future: list[dict]

    def __init__(self) -> None:
        self.messages = []
        self.edges = []
        self.future = []

    def raw_files(self, raw_dir: Path) -> list[Path]:
        """Raw files already on disk, for a convert without fetch."""
        if not raw_dir.exists():
            return []
        return sorted(
            path for path in raw_dir.rglob("*")
            if path.is_file() and not path.name.endswith(Fetcher.SIDECAR)
        )


class NetworkBlocked(RuntimeError):
    pass


@contextlib.contextmanager
def no_network():
    """Fail any socket use inside the block: convert() must work offline."""

    def refuse(*_args, **_kwargs):
        raise NetworkBlocked("convert() may not use the network; fetch() downloads raw files first.")

    saved = socket.socket.connect, socket.create_connection, socket.getaddrinfo
    socket.socket.connect = refuse  # type: ignore[method-assign]
    socket.create_connection = refuse  # type: ignore[assignment]
    socket.getaddrinfo = refuse  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect, socket.create_connection, socket.getaddrinfo = saved  # type: ignore[assignment]


def user_agent() -> str:
    contact = os.environ.get("ONFILE_CONTACT", "").strip() or "contact not set"
    return f"Ocite/1.0 (+{contact})"


@dataclass
class FetchResult:
    path: Path
    changed: bool
    status: int


class Fetcher:
    """One site, politely: a User-Agent with a contact, at most one request per
    min_interval seconds, retries with backoff (honouring Retry-After), and
    conditional requests so unchanged files are not downloaded or rewritten."""

    SIDECAR = ".fetch.json"

    def __init__(self, min_interval: float = DEFAULT_INTERVAL, retries: int = RETRIES, backoff: float = BACKOFF,
                 sleep=time.sleep, clock=time.monotonic, timeout: float = 60) -> None:
        self.timeout = timeout
        self.min_interval = max(min_interval, DEFAULT_INTERVAL)
        self.retries = retries
        self.backoff = backoff
        self._sleep = sleep
        self._clock = clock
        self._last = None

    def get(self, url: str, dest: Path, headers: dict | None = None) -> FetchResult:
        meta_path = dest.with_name(dest.name + self.SIDECAR)
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        headers = {**(headers or {}), "User-Agent": user_agent()}
        if dest.exists() and meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if dest.exists() and meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]
        attempt = 0
        while True:
            self._wait_turn()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.timeout) as response:
                    body = response.read()
                    status = response.status
                    etag = response.headers.get("ETag", "")
                    last_modified = response.headers.get("Last-Modified", "")
                break
            except urllib.error.HTTPError as error:
                if error.code == 304:
                    return FetchResult(dest, False, 304)
                if error.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    self._sleep(self._retry_after(error) or self.backoff * (2 ** attempt))
                    attempt += 1
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < self.retries:
                    self._sleep(self.backoff * (2 ** attempt))
                    attempt += 1
                    continue
                raise
        digest = hashlib.sha256(body).hexdigest()
        changed = not (dest.exists() and meta.get("sha256") == digest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if changed:
            dest.write_bytes(body)
        meta_path.write_text(
            json.dumps({"url": url, "etag": etag, "last_modified": last_modified, "sha256": digest}, indent=1),
            encoding="utf-8",
        )
        return FetchResult(dest, changed, status)

    def _wait_turn(self) -> None:
        now = self._clock()
        if self._last is not None:
            wait = self.min_interval - (now - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    @staticmethod
    def _retry_after(error: urllib.error.HTTPError) -> float:
        value = (error.headers or {}).get("Retry-After", "") if error.headers else ""
        if not value:
            return 0.0
        if value.strip().isdigit():
            return float(value.strip())
        try:
            when = parsedate_to_datetime(value)
            return max(0.0, when.timestamp() - time.time())
        except (TypeError, ValueError):
            return 0.0
