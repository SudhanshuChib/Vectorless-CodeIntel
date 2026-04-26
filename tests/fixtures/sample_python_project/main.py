"""Sample analytics pipeline — entry point for the fixture project."""

from src.config_loader import load_config
from src.data import clean_data, load_raw_data
from src.features import create_features
from src.model import train_model


def main() -> None:
    """Run the full training pipeline."""
    config = load_config("config.yaml")
    raw = load_raw_data(config["input_path"])
    clean = clean_data(raw)
    features = create_features(clean, config["feature_columns"])
    model = train_model(features, config["model"]["threshold"])
    print(f"Trained model: {model}")


if __name__ == "__main__":
    main()
