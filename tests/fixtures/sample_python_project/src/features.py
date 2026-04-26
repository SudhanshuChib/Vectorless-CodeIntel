"""Feature engineering."""

from typing import List

import pandas as pd


class FeatureBuilder:
    """Builds derived features from a cleaned dataframe."""

    def __init__(self, columns: List[str]) -> None:
        self.columns = columns
        self.feature_count = 0

    def build(self, df: pd.DataFrame) -> pd.DataFrame:
        """Apply all configured feature transformations."""
        result = self._select_columns(df)
        result = self._add_interactions(result)
        self.feature_count = len(result.columns)
        return result

    def _select_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        return df[self.columns]

    def _add_interactions(self, df: pd.DataFrame) -> pd.DataFrame:
        if len(df.columns) >= 2:
            df = df.copy()
            df["interaction"] = df.iloc[:, 0] * df.iloc[:, 1]
        return df


def create_features(df: pd.DataFrame, columns: List[str]) -> pd.DataFrame:
    """Top-level feature creation entry point."""
    builder = FeatureBuilder(columns)
    return builder.build(df)
