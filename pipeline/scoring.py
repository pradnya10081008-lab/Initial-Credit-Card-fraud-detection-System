"""The trained model, wrapped so every stored score carries the model version that produced it."""
import hashlib

import pandas as pd

from src import config, predict as core
from pipeline.schema import FEATURES


def model_version(artifacts: dict | None = None) -> str:
    name = (artifacts or {}).get("metadata", {}).get("model_name", "model").replace(" ", "")
    digest = hashlib.sha256(config.MODEL_PATH.read_bytes()).hexdigest()[:12]
    return f"{name}-{digest}"


class Scorer:
    def __init__(self, artifacts: dict | None = None):
        self.artifacts = artifacts or core.load_artifacts()
        self.threshold = float(self.artifacts["threshold"])
        self.version = model_version(self.artifacts)

    def score(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Returns a frame aligned with `frame` holding fraud_probability and flagged."""
        scored = core.predict_dataframe(frame[FEATURES], self.artifacts)
        out = pd.DataFrame({"fraud_probability": scored["fraud_probability"].to_numpy(dtype=float),
                            "flagged": scored["predicted_class"].to_numpy() == 1}, index=frame.index)
        return out
