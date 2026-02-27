"""YAML config loading and validation."""

from pathlib import Path
from typing import Any

import yaml


def load_config(path: str | Path) -> dict[str, Any]:
    """
    Load and validate bidssync.yaml config file.

    Returns the parsed config dict.
    Raises FileNotFoundError if the file doesn't exist.
    Raises ValueError if the config is invalid.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path) as f:
        config = yaml.safe_load(f)

    if not isinstance(config, dict):
        raise ValueError(f"Config file must be a YAML mapping, got {type(config).__name__}")

    return config


def get_source_config(config: dict[str, Any], source: str) -> dict[str, Any]:
    """Get configuration for a specific source (e.g., 'xnat', 'redcap')."""
    sources = config.get("sources", {})
    if source not in sources:
        return {}
    return sources[source]


def get_destination_config(config: dict[str, Any], destination: str) -> dict[str, Any]:
    """Get configuration for a specific destination (e.g., 'xnat')."""
    destinations = config.get("destinations", {})
    if destination not in destinations:
        return {}
    return destinations[destination]


def get_mapping_config(config: dict[str, Any]) -> dict[str, Any]:
    """Get mapping configuration."""
    return config.get("mapping", {})


def get_redcap_to_bids_config(config: dict[str, Any]) -> dict[str, Any]:
    """Get REDCap-to-BIDS field mapping configuration."""
    return config.get("redcap_to_bids", {})
