"""Tests for the transforms module."""
import pandas as pd
import pytest
from src.transforms import clean, enrich, FeatureBuilder


def test_clean_drops_nulls():
    df = pd.DataFrame({"event_id": [1, None, 2], "ts": ["a", "b", "c"]})
    result = clean(df)
    assert len(result) == 2


def test_clean_dedupes():
    df = pd.DataFrame({"event_id": [1, 1, 2], "ts": ["a", "b", "c"]})
    result = clean(df)
    assert len(result) == 2


def test_enrich_adds_hour_when_configured():
    df = pd.DataFrame({"ts": ["2024-01-01 13:00:00"]})
    result = enrich(df, {"include_hour": True})
    assert "hour" in result.columns
    assert result["hour"].iloc[0] == 13


def test_FeatureBuilder_fills_missing_columns():
    df = pd.DataFrame({"x": [1, 2]})
    fb = FeatureBuilder(["x", "y"])
    result = fb.build(df)
    assert "y" in result.columns
    assert (result["y"] == 0).all()
