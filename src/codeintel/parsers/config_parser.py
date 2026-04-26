"""Configuration file parser.

Per Req 8.7, we extract every (nested) key into a `ConfigurationArtifact`,
flattening nested structures with dotted paths (e.g. `database.connection.host`).

Sensitive keys are MASKED — we record their presence but never the value
(per Req 8.7.2). Sensitivity is determined by case-insensitive substring
match against config-driven patterns.
"""

from __future__ import annotations

import configparser
import json
import sys
from pathlib import Path
from typing import Any

from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.schema.artifacts import ConfigurationArtifact
from codeintel.utils.ids import config_id
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

_MASK_VALUE = "***MASKED***"


class ConfigParser(BaseParser):
    """Parser for YAML / JSON / TOML / INI / .env files."""

    name = "config"

    def __init__(self, sensitive_key_patterns: list[str]) -> None:
        # Lowercase once; substring matching is case-insensitive.
        self._sensitive_lc = [p.lower() for p in (sensitive_key_patterns or [])]

    def parse(self, file_path: Path, relative_path: str) -> ParseOutcome:
        outcome = ParseOutcome()
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            outcome.parse_error = f"Could not read config: {exc}"
            return outcome

        outcome.line_count = text.count("\n") + 1

        suffix = file_path.suffix.lower()
        name_lc = file_path.name.lower()

        try:
            if suffix in {".yaml", ".yml"}:
                data = self._parse_yaml(text)
            elif suffix == ".json":
                data = self._parse_json(text)
            elif suffix == ".toml":
                data = self._parse_toml(text)
            elif suffix in {".ini", ".cfg"}:
                data = self._parse_ini(text)
            elif suffix == ".env" or name_lc.startswith(".env"):
                data = self._parse_env(text)
            else:
                outcome.parse_error = f"Unknown config file extension: {suffix}"
                return outcome
        except Exception as exc:
            outcome.parse_error = f"Config parse failed: {type(exc).__name__}: {exc}"
            return outcome

        # Flatten and emit ConfigurationArtifacts.
        for key_path, value in _flatten(data):
            is_sensitive = self._is_sensitive(key_path)
            outcome.config_artifacts.append(
                ConfigurationArtifact(
                    config_id=config_id(relative_path, key_path),
                    file_path=relative_path,
                    key_path=key_path,
                    value=_MASK_VALUE if is_sensitive else _coerce_value(value),
                    is_sensitive=is_sensitive,
                )
            )

        return outcome

    # ----------------------------------------------------------- format-specific

    def _parse_yaml(self, text: str) -> Any:
        import yaml
        return yaml.safe_load(text) or {}

    def _parse_json(self, text: str) -> Any:
        return json.loads(text) if text.strip() else {}

    def _parse_toml(self, text: str) -> Any:
        # tomllib is stdlib in Python 3.11+. For 3.10, fall back to `tomli`.
        if sys.version_info >= (3, 11):
            import tomllib
            return tomllib.loads(text)
        try:
            import tomli  # type: ignore[import-not-found]
            return tomli.loads(text)
        except ImportError as exc:
            raise ImportError(
                "Python 3.10 needs `pip install tomli` for TOML support."
            ) from exc

    def _parse_ini(self, text: str) -> dict:
        cfg = configparser.ConfigParser()
        cfg.read_string(text)
        result: dict[str, dict[str, str]] = {}
        # Include the DEFAULT section if non-empty.
        if cfg.defaults():
            result["DEFAULT"] = dict(cfg.defaults())
        for section in cfg.sections():
            result[section] = dict(cfg[section])
        return result

    def _parse_env(self, text: str) -> dict[str, str]:
        """Parse a dotenv file as KEY=value pairs.

        Supports:
          - KEY=value (no quotes)
          - KEY="value with spaces"
          - KEY='value'
          - export KEY=value
          - # comments
          - blank lines
        """
        out: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):]
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            # Strip wrapping quotes
            if (
                len(value) >= 2
                and ((value[0] == value[-1] == '"') or (value[0] == value[-1] == "'"))
            ):
                value = value[1:-1]
            if key:
                out[key] = value
        return out

    # --------------------------------------------------------------- sensitivity

    def _is_sensitive(self, key_path: str) -> bool:
        """Match the LAST segment of the key path against patterns.

        We check the last segment (e.g. `password` in `database.password`)
        because nested keys like `db.password` should mask, but a top-level
        section literally named "passwords" with non-sensitive children
        should not falsely mask everything inside it.
        """
        if not self._sensitive_lc:
            return False
        last = key_path.split(".")[-1].lower()
        return any(pat in last for pat in self._sensitive_lc)


# =========================================================================
# Module-level helpers
# =========================================================================


def _flatten(data: Any, prefix: str = "") -> list[tuple[str, Any]]:
    """Flatten nested dicts/lists into [(key_path, value), ...].

    Lists are kept whole (not exploded into [0], [1] paths) — they're often
    enum values or argument arrays, and exploding them creates noise.
    Scalars below dicts get a dotted path; scalars at the root get a
    bare-name path.
    """
    out: list[tuple[str, Any]] = []
    if isinstance(data, dict):
        for k, v in data.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                out.extend(_flatten(v, key))
            else:
                out.append((key, v))
    else:
        # Top-level scalar or list — treat as a single root entry.
        if prefix:
            out.append((prefix, data))
        else:
            out.append(("__root__", data))
    return out


def _coerce_value(value: Any) -> Any:
    """Ensure the value matches our schema's allowed types.

    Allowed: str | int | float | bool | None | list | dict.
    Anything else (e.g. datetime, custom objects) is stringified.
    """
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)
