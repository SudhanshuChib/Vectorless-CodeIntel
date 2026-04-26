"""Tests for utils."""

import pandas as pd

from src.utils import clean_data


def test_clean_data_drops_nulls() -> None:
    df = pd.DataFrame({"a": [1, None, 3]})
    result = clean_data(df)
    assert len(result) == 2
