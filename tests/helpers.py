"""Shared builders for the cloud-edition tests. Random rows only: no dataset file is needed."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from pipeline.schema import FEATURES


def raw_rows(n=10, *, seed=0, ip="203.0.113.7", prefix="t", fraud_like=0, event_time=None, columns="aliases"):
    """n raw transactions in a producer's naming (aliases) or the canonical naming. The first `fraud_like` rows are
    shifted far into the region the trained model flags."""
    rng = np.random.default_rng(seed)
    when = (event_time or datetime.now(timezone.utc)).isoformat()
    d = {"transaction_id" if columns == "aliases" else "txn_id": [f"{prefix}{i}" for i in range(n)],
         "timestamp" if columns == "aliases" else "event_time": [when] * n,
         "ip" if columns == "aliases" else "client_ip": [ip] * n,
         "account_id" if columns == "aliases" else "account_ref": [f"acct-{i % 3}" for i in range(n)],
         "Time": rng.uniform(0, 1e5, n)}
    for i in range(1, 29):
        d[f"V{i}" if columns != "aliases" else f"v{i}"] = rng.normal(0, 1, n)
    d["amount" if columns == "aliases" else "Amount"] = rng.uniform(1, 300, n)
    df = pd.DataFrame(d)
    if fraud_like:
        low = [f"v{i}" if columns == "aliases" else f"V{i}" for i in (14, 12, 10, 3, 17, 16, 7, 1)]
        for c in low:
            df.loc[: fraud_like - 1, c] -= 8
        for c in ([f"v{i}" if columns == "aliases" else f"V{i}" for i in (4, 11)]):
            df.loc[: fraud_like - 1, c] += 5
    return df


def canonical_rows(n=10, **kw):
    return raw_rows(n, columns="canonical", **kw)[["txn_id", "event_time", "client_ip", "account_ref"] + FEATURES]
