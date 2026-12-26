"""Local transaction simulator: the demonstration feed that makes the dashboard live without any payment provider.

What it does, every interval:
  1. Picks one held-out transaction from data/creditcard.csv (the test split the model never trained on).
  2. Gives it a unique transaction id and a current timestamp.
  3. Assigns a clearly labelled SIMULATED location (pipeline/geo.py, location_source='demo').
  4. Scores it with the saved Random Forest. Nothing is random about the prediction: it always comes from the model.
  5. Writes it to PostgreSQL through the same ingestion path every real source uses (validation, de-duplication,
     one database transaction, alert creation).

What it never does:
  * invent a fraud prediction or a probability,
  * write anything without is_demo = true,
  * run in production (APP_ENV=prod is refused).

The fraud demonstration rate (sample_fraud) only changes WHICH held-out rows are picked. It does not change the model's
verdict. The true labels are kept separately (raw.demo_label) so you can compare them with the model; they are never used
to make a prediction.

Control: the simulator reads its desired state (running / paused / stopped) from the simulator_state table, so the dashboard
can start, pause and stop it. Run it with:  python -m pipeline.simulator
"""
import argparse
import logging
import os
import random
import socket
import sys
import time
import uuid
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import sqlalchemy as sa

from pipeline import firewall_sim, geo
from pipeline.db import Repository, get_engine
from pipeline.logging_setup import setup_logging
from pipeline.schema import FEATURES, load_mapping, map_frame, validate_frame
from pipeline.scoring import Scorer
from pipeline.settings import load_settings

log = logging.getLogger("pipeline.simulator")
SOURCE_ID = "simulator:local"
MIN_INTERVAL, MAX_INTERVAL = 0.5, 30.0


def _check_allowed() -> None:
    if load_settings().is_prod:
        raise SystemExit("The simulator is a demonstration tool and is refused when APP_ENV=prod.")


def load_held_out() -> tuple[pd.DataFrame, pd.Series]:
    """The held-out test split, exactly as the model was evaluated on it."""
    from src import preprocessing
    _, X_test, _, y_test, _ = preprocessing.get_train_test_data()
    return X_test.reset_index(drop=True), y_test.reset_index(drop=True)


class Simulator:
    def __init__(self, engine, features: pd.DataFrame, labels: pd.Series, scorer: Scorer, *, seed: int | None = None):
        self.engine = engine
        self.repo = Repository(engine)
        self.scorer = scorer
        self.mapping = load_mapping()
        self.rng = random.Random(seed)
        self.X = features[FEATURES].reset_index(drop=True)
        self.y = pd.to_numeric(pd.Series(labels), errors="coerce").reset_index(drop=True)
        self.pos = np.flatnonzero(self.y.to_numpy() == 1)
        self.neg = np.flatnonzero(self.y.to_numpy() != 1)
        self.instance = f"{socket.gethostname()}:{os.getpid()}"

    # ----------------------------------------------------------------- control state
    def read_control(self) -> dict:
        with self.engine.connect() as c:
            row = c.execute(sa.text("SELECT status, interval_s, sample_fraud FROM simulator_state WHERE id = 1")).mappings().first()
        if row is None:
            raise RuntimeError("simulator_state row is missing: run the migrations.")
        return dict(row)

    def heartbeat(self, status: str | None = None, error: str | None = None, produced_delta: int = 0) -> None:
        with self.engine.begin() as c:
            c.execute(sa.text(
                "UPDATE simulator_state SET heartbeat_at = now(), last_error = :e, produced = produced + :p, "
                "status = COALESCE(:s, status), "
                "started_at = CASE WHEN :s = 'running' AND started_at IS NULL THEN now() ELSE started_at END "
                "WHERE id = 1"), {"e": error, "p": produced_delta, "s": status})

    # ----------------------------------------------------------------- one transaction
    def _pick(self, sample_fraud: float) -> int:
        want_fraud = len(self.pos) > 0 and self.rng.random() < sample_fraud
        pool = self.pos if want_fraud else self.neg
        return int(pool[self.rng.randrange(len(pool))])

    def make_frame(self, sample_fraud: float) -> tuple[pd.DataFrame, pd.Series]:
        idx = self._pick(sample_fraud)
        now = datetime.now(timezone.utc)
        # letters and digits mixed (hex) so the id can never be a long digit run that a card-number check might read
        txn_id = f"SIM-{now:%Y%m%d}-{uuid.uuid4().hex[:12].upper()}"
        row = self.X.iloc[[idx]].copy()
        frame = pd.DataFrame({
            "txn_id": [txn_id],
            "event_time": [now.isoformat()],
            "client_ip": [None],
            "account_ref": [f"sim-acct-{self.rng.randrange(1, 500):04d}"],
            "merchant_id": [None],
        })
        frame = pd.concat([frame, row.reset_index(drop=True)], axis=1)
        return frame, pd.Series([int(self.y.iloc[idx])])

    def process_one(self, sample_fraud: float) -> dict:
        raw, demo_label = self.make_frame(sample_fraud)
        mapped = map_frame(raw, self.mapping)
        validated = validate_frame(mapped, self.mapping, source="simulator", allow_old=False)
        if validated.rejects is not None and len(validated.rejects):
            self.repo.record_rejects("simulator", validated.rejects)
            raise RuntimeError("the simulated transaction failed validation: " + validated.rejects.iloc[0]["reason"])
        valid = validated.valid
        scored = valid.join(self.scorer.score(valid))           # the saved model, nothing else
        # location: simulated, deterministic per transaction key, labelled as demo
        loc = geo.demo_location(valid.loc[0, "txn_key"])
        scored["city"], scored["state"] = loc.city, loc.state
        scored["latitude"], scored["longitude"] = loc.latitude, loc.longitude
        scored["location_source"], scored["is_demo"] = geo.LOCATION_DEMO, True
        scored["demo_label"] = int(demo_label.iloc[0])
        result = self.repo.ingest_batch(scored, model_version=self.scorer.version, threshold=self.scorer.threshold,
                                        source_id=SOURCE_ID, kind="simulator", file=None)
        return {"txn_id": raw.loc[0, "txn_id"], "inserted": result.inserted, "flagged": bool(scored.loc[0, "flagged"]),
                "probability": float(scored.loc[0, "fraud_probability"]), "city": loc.city}

    # ----------------------------------------------------------------- loop
    def run(self, *, interval: float | None = None, max_items: int | None = None, stop_after: float | None = None) -> int:
        """Run until stopped. Returns how many transactions were written. The controls are read every tick."""
        produced, started = 0, time.monotonic()
        self.heartbeat(status=None)
        while True:
            control = self.read_control()
            status = control["status"]
            if status == "stopped":
                self.heartbeat(status="stopped")
                log.info("simulator stopped", extra={"event": "simulator_stopped", "produced": produced})
                return produced
            if status == "paused":
                self.heartbeat()
                time.sleep(1.0)
            else:
                try:
                    out = self.process_one(control["sample_fraud"])
                    produced += out["inserted"]
                    self.heartbeat(status="running", produced_delta=out["inserted"])
                    # Populate the Firewall page during the local demo too. These use
                    # documentation-only IP ranges and remain explicitly simulated.
                    if produced and produced % 3 == 0:
                        try:
                            firewall_sim.store(self.engine, firewall_sim.make_events(2))
                        except Exception as exc:
                            log.warning("simulated firewall event write failed", extra={
                                "event": "firewall_sim_error", "error": type(exc).__name__})
                    log.info("simulated transaction stored", extra={
                        "event": "simulator_txn", "txn_id": out["txn_id"], "flagged": out["flagged"],
                        "probability": round(out["probability"], 4), "city": out["city"]})
                except Exception as exc:
                    self.heartbeat(error=f"{type(exc).__name__}: {str(exc)[:200]}")
                    log.error("simulated transaction failed", extra={"event": "simulator_error",
                              "error": type(exc).__name__})
                    time.sleep(2.0)
                wait = interval if interval is not None else control["interval_s"]
                time.sleep(min(max(float(wait), MIN_INTERVAL), MAX_INTERVAL))
            if max_items is not None and produced >= max_items:
                self.heartbeat(status="stopped")
                return produced
            if stop_after is not None and time.monotonic() - started >= stop_after:
                self.heartbeat(status="stopped")
                return produced


def set_control(engine, *, status: str | None = None, interval_s: float | None = None,
                sample_fraud: float | None = None) -> None:
    """Used by the dashboard buttons and by the CLI. Values are validated and bound as parameters."""
    if status is not None and status not in {"running", "paused", "stopped"}:
        raise ValueError("status must be running, paused or stopped")
    if interval_s is not None and not (MIN_INTERVAL <= float(interval_s) <= MAX_INTERVAL):
        raise ValueError(f"interval must be between {MIN_INTERVAL} and {MAX_INTERVAL} seconds")
    if sample_fraud is not None and not (0.0 <= float(sample_fraud) <= 1.0):
        raise ValueError("sample_fraud must be between 0 and 1")
    with engine.begin() as c:
        c.execute(sa.text(
            "UPDATE simulator_state SET status = COALESCE(:s, status), interval_s = COALESCE(:i, interval_s), "
            "sample_fraud = COALESCE(:f, sample_fraud), "
            "started_at = CASE WHEN :s = 'running' AND started_at IS NULL THEN now() ELSE started_at END "
            "WHERE id = 1"), {"s": status, "i": interval_s, "f": sample_fraud})


def main(argv=None) -> int:
    setup_logging()
    _check_allowed()
    p = argparse.ArgumentParser(description="Local transaction simulator (demonstration only).")
    p.add_argument("--interval", type=float, default=None, help="seconds between transactions (default: the stored value)")
    p.add_argument("--sample-fraud", type=float, default=None, help="share of demo transactions drawn from known fraud rows")
    p.add_argument("--start", action="store_true", help="set the stored state to running before starting")
    p.add_argument("--max", type=int, default=None, help="stop after this many transactions")
    args = p.parse_args(argv)
    engine = get_engine()
    if args.start or args.interval is not None or args.sample_fraud is not None:
        set_control(engine, status="running" if args.start else None, interval_s=args.interval, sample_fraud=args.sample_fraud)
    X, y = load_held_out()
    sim = Simulator(engine, X, y, Scorer())
    n = sim.run(max_items=args.max)
    print(f"simulator finished: {n} transactions stored")
    return 0


if __name__ == "__main__":
    sys.exit(main())
