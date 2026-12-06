"""Load on-file/.env without printing it.

A variable that is already set is left alone. Values are never logged.
"""

from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path | None = None) -> None:
    env_path = path if path is not None else Path(__file__).resolve().parents[1] / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not key or value == "" or key in os.environ:
            continue
        os.environ[key] = value
