"""Config loading and merging.

Defaults live in `config/default.yaml` (shipped with the package). Users can
override via `--config <path>`; the user config is shallow-merged on top of
the default.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "default.yaml"


def load_config(user_config_path: Path | None = None) -> dict[str, Any]:
    """Load config, merging user overrides on top of defaults."""
    with DEFAULT_CONFIG_PATH.open("r", encoding="utf-8") as f:
        base: dict[str, Any] = yaml.safe_load(f) or {}
    if user_config_path is None:
        return base
    if not user_config_path.is_file():
        raise FileNotFoundError(f"Config not found: {user_config_path}")
    with user_config_path.open("r", encoding="utf-8") as f:
        user: dict[str, Any] = yaml.safe_load(f) or {}
    return _deep_merge(base, user)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursive dict merge — override wins, but both subtrees survive."""
    result = deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result
