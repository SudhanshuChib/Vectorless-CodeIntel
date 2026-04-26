"""ETL pipeline for the analytics project."""
from __future__ import annotations

import pandas as pd
import yaml
from sqlalchemy import create_engine

from src.transforms import clean, enrich

CONFIG_PATH = "configs/pipeline.yaml"
RAW_DATA_PATH = "data/raw_events.csv"


def load_config(path: str = CONFIG_PATH) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def load_raw_events(engine) -> pd.DataFrame:
    """Load raw events from the database."""
    return pd.read_sql(
        "SELECT event_id, user_id, event_type, ts FROM raw_events WHERE ts > NOW() - INTERVAL '7 days'",
        engine,
    )


def write_cleaned(df: pd.DataFrame, path: str) -> None:
    """Write cleaned events to disk as Parquet."""
    df.to_parquet(path)


def main() -> None:
    config = load_config()
    engine = create_engine(config["database"]["url"])
    raw = load_raw_events(engine)
    cleaned = clean(raw)
    enriched = enrich(cleaned, config["features"])
    write_cleaned(enriched, "data/cleaned.parquet")
    print(f"Wrote {len(enriched)} rows.")


if __name__ == "__main__":
    main()
