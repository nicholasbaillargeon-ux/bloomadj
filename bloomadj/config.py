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
            v = v.split(" #", 1)[0]
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass
class Settings:
    lake_dir: Path = field(default_factory=lambda: Path(
        os.environ.get("BA_LAKE_DIR", str(Path.home() / "market-lab/data/lake"))))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("BA_DATA_DIR", str(ROOT / "data"))))
    host: str = os.environ.get("BA_HOST", "127.0.0.1")
    port: int = int(os.environ.get("BA_PORT", "8150"))
    # Where the market screen, backtest report, split repairs and (public copy) the signal ledger are read from
    shared_dir: Path | None = field(default_factory=lambda: Path(os.environ["BA_SHARED_DIR"]) if os.environ.get("BA_SHARED_DIR") else None)
    public: bool = os.environ.get("BA_PUBLIC", "") == "1"     # live data for strangers: a workspace per browser, usage limits (public.py)
    model_per_day: int = int(os.environ.get("BA_MODEL_PER_DAY", "60"))      # public copy only: questions and summaries, all visitors together
    demo: bool = os.environ.get("BA_DEMO", "") == "1"         # public demo: simulated data, read-only
    offline: bool = os.environ.get("BA_OFFLINE", "") == "1" or os.environ.get("BA_DEMO", "") == "1"   # never touch the network
    # ASK and filing summaries: any OpenAI-compatible endpoint. Without a key they say so and everything else works.
    llm_base: str = os.environ.get("BA_LLM_BASE_URL", "").rstrip("/")
    llm_key: str = os.environ.get("BA_LLM_API_KEY", "")
    llm_models: tuple = tuple(m.strip() for m in os.environ.get("BA_LLM_MODELS", "").split(",") if m.strip())
    # ALRT: the topic name is the only credential ntfy has, so it stays in .env
    ntfy_server: str = os.environ.get("BA_NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    ntfy_topic: str = os.environ.get("BA_NTFY_TOPIC", "")
    # LIVE: JSON with {"live": [{"time", "value"}]} from another paper account, drawn beside the strategies
    algo_url: str = os.environ.get("BA_ALGO_URL", "")
    algo_name: str = os.environ.get("BA_ALGO_NAME", "My algo")

    def __post_init__(self):
        if self.shared_dir is None:
            self.shared_dir = self.data_dir
        if self.public:
            self.ntfy_topic = self.algo_url = ""      # the owner's phone and paper account
        if self.demo:
            self.lake_dir = self.data_dir / "demo-lake"
            self.llm_base = self.llm_key = self.ntfy_topic = self.algo_url = ""      # a .env next to the code must not reach the public copy
            self.llm_models = ()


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
