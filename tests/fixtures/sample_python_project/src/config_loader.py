"""Config loading helpers."""

import yaml

DEFAULT_CONFIG_PATH = "config.yaml"
MAX_RETRIES = 3


def load_config(path: str = DEFAULT_CONFIG_PATH) -> dict:
    """Load a YAML config file from disk."""
    with open(path) as f:
        return yaml.safe_load(f)


def get_threshold(config: dict) -> float:
    """Pull the model threshold out of a loaded config."""
    return config["model"]["threshold"]
