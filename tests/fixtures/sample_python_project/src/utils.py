"""Sample project utilities."""

import json
from pathlib import Path

import pandas as pd

DEFAULT_THRESHOLD = 0.5
MAX_ROWS = 10000


def read_config(path: str) -> dict:
    """Read a JSON config file."""
    return json.loads(Path(path).read_text())


def load_data(csv_path: str) -> pd.DataFrame:
    """Load a CSV file as a DataFrame."""
    df = pd.read_csv(csv_path)
    return df.head(MAX_ROWS)


def clean_data(df: pd.DataFrame) -> pd.DataFrame:
    """Drop null rows and reset the index."""
    cleaned = df.dropna()
    return cleaned.reset_index(drop=True)
