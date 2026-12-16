import os
import tempfile

# Must be set before bloomadj.config is imported: tests never touch the network or the user's data
os.environ["BA_OFFLINE"] = "1"
for k in ("BA_LLM_BASE_URL", "BA_LLM_API_KEY", "BA_LLM_MODELS", "BA_NTFY_TOPIC", "BA_ALGO_URL", "BA_DEMO", "BA_PUBLIC", "BA_SHARED_DIR"):
    os.environ[k] = ""                  # a developer's .env must not leak into the tests
os.environ["BA_DATA_DIR"] = tempfile.mkdtemp(prefix="bloomadj-test-")
REAL_LAKE = os.environ.get("BA_LAKE_DIR", os.path.expanduser("~/market-lab/data/lake"))
_lake = tempfile.mkdtemp(prefix="bloomadj-lake-")
os.environ["BA_LAKE_DIR"] = _lake

import numpy as np
import pandas as pd
import pytest

from bloomadj.strategies import WIDE


def _bars(seed: int, n: int = 1900) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-11", periods=n, tz="UTC", name="ts")
    r = rng.normal(0.0003, 0.011, n)
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[100, c[:-1]] * np.exp(rng.normal(0, 0.003, n))
    hi, lo = np.maximum(o, c) * 1.004, np.minimum(o, c) * 0.996
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "adj_close": c * np.linspace(0.9, 1, n),
                         "volume": rng.integers(1e6, 5e6, n).astype(float)}, index=idx)


for i, s in enumerate(WIDE + ["AAPL", "JPM", "XOM"]):
    d = os.path.join(_lake, f"symbol={s}")
    os.makedirs(d)
    _bars(i).to_parquet(os.path.join(d, f"{s}.parquet"))


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from bloomadj.app import app
    with TestClient(app) as c:
        yield c
