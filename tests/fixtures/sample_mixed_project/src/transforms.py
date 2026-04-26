"""Data transforms used by the ETL pipeline."""
from __future__ import annotations

import pandas as pd


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Drop nulls and duplicate event_ids."""
    return df.dropna(subset=["event_id"]).drop_duplicates(subset=["event_id"])


def enrich(df: pd.DataFrame, feature_config: dict) -> pd.DataFrame:
    """Add derived columns based on the feature config."""
    df = df.copy()
    if feature_config.get("include_hour"):
        df["hour"] = pd.to_datetime(df["ts"]).dt.hour
    if feature_config.get("include_weekday"):
        df["weekday"] = pd.to_datetime(df["ts"]).dt.dayofweek
    return df


class FeatureBuilder:
    """OO-style feature builder used by the model side of the pipeline."""

    def __init__(self, feature_names: list[str]) -> None:
        self.feature_names = feature_names

    def build(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        for name in self.feature_names:
            if name not in out.columns:
                out[name] = 0
        return out
