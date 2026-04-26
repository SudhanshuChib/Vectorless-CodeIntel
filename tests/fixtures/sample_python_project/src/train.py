"""Model training."""

from typing import Any

import pandas as pd

from src.utils import clean_data


class FeatureBuilder:
    """Builds features from a cleaned DataFrame."""

    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold
        self.feature_names: list[str] = []

    def build(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute features and return the augmented frame."""
        cleaned = clean_data(df)
        cleaned["score"] = cleaned.iloc[:, 0] * self.threshold
        self.feature_names = list(cleaned.columns)
        return cleaned

    @staticmethod
    def list_default_features() -> list[str]:
        return ["score", "is_above_threshold"]


def train_model(df: pd.DataFrame, config: dict[str, Any]) -> dict:
    """Train a trivial model and return its parameters."""
    builder = FeatureBuilder(threshold=config.get("threshold", 0.5))
    features = builder.build(df)
    return {"n_rows": len(features), "columns": list(features.columns)}
