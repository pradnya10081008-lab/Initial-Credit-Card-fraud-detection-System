"""DEVELOPMENT ONLY. Feeds the pipeline with the held-out test transactions of the original dataset so the whole
system can be tried on a laptop without any Google account. It is refused when APP_ENV=prod, and it needs
ALLOW_SYNTHETIC_DATA=true, because the client IPs, account tokens and firewall events it adds are INVENTED."""
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import numpy as np
import pandas as pd

from pipeline.netlogs.model import NetworkEvent
from pipeline.schema import FEATURES
from pipeline.settings import load_settings
from pipeline.sources.base import PulledBatch, Source, SourceError

TEST_NET_2 = "198.51.100."          # RFC 5737 documentation range: guaranteed not to be a real host


@lru_cache(maxsize=1)
def _held_out():
    from src import preprocessing
    _, X_test, _, y_test, _ = preprocessing.get_train_test_data()
    return X_test.reset_index(drop=True), y_test.reset_index(drop=True)


class ReplaySource(Source):
    kind = "replay"

    def __init__(self, per_pull: int = 5, fraud_share: float = 0.03, seed: int | None = None, features=None, labels=None):
        s = load_settings()
        if s.is_prod:
            raise SourceError("The replay source is for development and is disabled when APP_ENV=prod.")
        if not s.allow_synthetic:
            raise SourceError("Set ALLOW_SYNTHETIC_DATA=true to use the replay source (it invents IPs and firewall events).")
        self.source_id = "replay:dev"
        self.per_pull, self.fraud_share = per_pull, fraud_share
        self.rng = np.random.default_rng(seed)
        self.X, self.y = (features, labels) if features is not None else _held_out()
        self.pos = {1: np.flatnonzero(self.y.to_numpy() == 1), 0: np.flatnonzero(self.y.to_numpy() != 1)}
        self.last_network_events: list[dict] = []

    def pull(self, cursor, limit):
        n = min(self.per_pull, limit)
        picks = [int(self.rng.choice(self.pos[1 if (len(self.pos[1]) and self.rng.random() < self.fraud_share) else 0]))
                 for _ in range(n)]
        now = datetime.now(timezone.utc)
        frame = self.X.iloc[picks][FEATURES].copy().reset_index(drop=True)
        frame["Time"] = frame["Time"].astype(float)
        frame.insert(0, "txn_id", [f"replay-{uuid.uuid4().hex[:12]}" for _ in picks])
        frame.insert(1, "event_time", [now.isoformat()] * len(picks))
        frame.insert(2, "client_ip", [f"{TEST_NET_2}{int(self.rng.integers(1, 255))}" for _ in picks])
        frame.insert(3, "account_ref", [f"acct-{int(self.rng.integers(1, 300)):04d}" for _ in picks])
        # invented firewall activity: blocked requests from the same IP shortly before about half of the fraud rows
        events = []
        for row, pos in zip(frame.itertuples(index=False), picks):
            if self.y.iloc[pos] == 1 and self.rng.random() < 0.5:
                for k in range(int(self.rng.integers(2, 6))):
                    t = now - timedelta(seconds=int(self.rng.integers(5, 540)))
                    events.append(NetworkEvent(event_time=t, source="cloud_armor", src_ip=row.client_ip, action="DENY",
                                               rule="demo-waf#1000", raw={"synthetic": True, "n": k}).to_record())
        self.last_network_events = events
        return PulledBatch(frame=frame)
