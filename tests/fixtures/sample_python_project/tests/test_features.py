"""Tests for the features module."""

import pandas as pd

from src.features import FeatureBuilder, create_features


def test_feature_builder_counts_columns():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    builder = FeatureBuilder(["a", "b"])
    result = builder.build(df)
    assert builder.feature_count == len(result.columns)


def test_create_features_returns_dataframe():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    result = create_features(df, ["a", "b"])
    assert isinstance(result, pd.DataFrame)
