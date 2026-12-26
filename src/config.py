"""Central place for paths and constants used by every module.

Keeping them here means a path or column name only has to be changed once.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "creditcard.csv"
MODELS_DIR = ROOT / "models"
CANDIDATES_DIR = MODELS_DIR / "candidates"
REPORTS_DIR = ROOT / "reports"
FIGURES_DIR = REPORTS_DIR / "figures"

MODEL_PATH = MODELS_DIR / "fraud_detection_model.pkl"
PREPROCESSOR_PATH = MODELS_DIR / "preprocessing_pipeline.pkl"
METADATA_PATH = MODELS_DIR / "model_metadata.json"

TARGET = "Class"

# V1..V28 are anonymised PCA components. Their real-world meaning is unknown.
PCA_FEATURES = [f"V{i}" for i in range(1, 29)]
# Time and Amount are the only two columns that are NOT already scaled by PCA.
SCALE_FEATURES = ["Time", "Amount"]
# Column order exactly as it appears in creditcard.csv (without the target).
FEATURE_COLUMNS = ["Time"] + PCA_FEATURES + ["Amount"]

RANDOM_STATE = 42
TEST_SIZE = 0.20
CV_FOLDS = 3

# Oversampling target: fraud rows become 10% of the legitimate row count.
# (Fully balancing 226k rows would be very slow and tends to over-fit.)
OVERSAMPLING_RATIO = 0.10
