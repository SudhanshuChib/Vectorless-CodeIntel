"""Pipeline entry point."""

from src.train import train_model
from src.utils import load_data, read_config


def main(config_path: str = "config.json") -> dict:
    """Run the full pipeline."""
    config = read_config(config_path)
    df = load_data(config["data_path"])
    return train_model(df, config)


if __name__ == "__main__":
    print(main())
