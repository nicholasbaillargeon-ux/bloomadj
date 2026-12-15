"""Runtime configuration, read from the environment (and an optional .env beside the project)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass
class Settings:
    lake_dir: Path = field(default_factory=lambda: Path(
        os.environ.get("BA_LAKE_DIR", str(Path.home() / "market-lab/data/lake"))))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("BA_DATA_DIR", str(ROOT / "data"))))
    host: str = os.environ.get("BA_HOST", "0.0.0.0")
    port: int = int(os.environ.get("BA_PORT", "8150"))
    offline: bool = os.environ.get("BA_OFFLINE", "") == "1"  # tests: never touch the network


settings = Settings()

# Yahoo-style symbols. The first character rules out "." and "-", so nothing here can climb a path.
SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,14}$")


class BadInput(ValueError):
    """The caller asked for something that cannot be answered; shown to them verbatim."""


def norm_symbol(raw: str) -> str:
    s = (raw or "").strip().upper()
    if not SYMBOL_RE.match(s):
        raise BadInput(f"'{raw[:20]}' is not a valid symbol")
    # Share classes: the lake and Yahoo both write BRK-B where a person types BRK.B
    if re.fullmatch(r"[A-Z]{1,5}\.[AB]", s):
        s = s.replace(".", "-")
    return s


def norm_symbols(raw: list[str] | str, limit: int = 40) -> list[str]:
    parts = re.split(r"[\s,;]+", raw) if isinstance(raw, str) else raw
    out = list(dict.fromkeys(norm_symbol(p) for p in parts if p and p.strip()))
    if not out:
        raise BadInput("no symbols given")
    if len(out) > limit:
        raise BadInput(f"at most {limit} symbols, got {len(out)}")
    return out
