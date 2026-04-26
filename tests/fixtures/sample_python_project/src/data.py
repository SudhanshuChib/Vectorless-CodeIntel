"""Raw-data ingestion and cleaning."""

import pandas as pd


def load_raw_data(path: str) -> pd.DataFrame:
    """Read raw CSV from disk."""
    return pd.read_csv(path)


def clean_data(df: pd.DataFrame) -> pd.DataFrame:
    """Drop nulls and reset index."""
    return df.dropna().reset_index(drop=True)
