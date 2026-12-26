"""Thin dashboard wrappers around src.predict (still no Streamlit code)."""
from functools import lru_cache

from src import config, predict as core


def _file_signature() -> tuple:
    """Changes whenever a model file is replaced, so a retrained model is picked up without
    restarting the app (and a stale model is never used)."""
    paths = (config.MODEL_PATH, config.PREPROCESSOR_PATH, config.METADATA_PATH)
    return tuple(p.stat().st_mtime_ns if p.exists() else None for p in paths)


@lru_cache(maxsize=2)
def _load(signature: tuple) -> dict:
    return core.load_artifacts()


def get_artifacts() -> dict:
    return _load(_file_signature())


def artifacts_or_error():
    """Return (artifacts, None) or (None, message) so pages can show a friendly notice."""
    try:
        return get_artifacts(), None
    except core.ArtifactsMissingError as exc:
        return None, str(exc)
    except Exception as exc:  # corrupted file, version mismatch, ...
        return None, f"The saved model could not be loaded ({type(exc).__name__}: {exc}). Retrain it with python -m src.train_model && python -m src.evaluate_model."


def run_single(values: dict) -> dict:
    return core.predict_single(values, get_artifacts())
