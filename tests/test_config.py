"""Tests for bidssync.config module."""

import pytest

from bidssync.config import (
    get_destination_config,
    get_mapping_config,
    get_redcap_to_bids_config,
    get_source_config,
    load_config,
)


class TestLoadConfig:
    def test_loads_valid_yaml(self, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("bids_dir: ./data\nsources:\n  xnat:\n    host: https://example.org\n")
        config = load_config(config_file)
        assert config["bids_dir"] == "./data"
        assert config["sources"]["xnat"]["host"] == "https://example.org"

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nonexistent.yaml")

    def test_invalid_yaml_type(self, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("- just\n- a\n- list\n")
        with pytest.raises(ValueError, match="YAML mapping"):
            load_config(config_file)


class TestGetSourceConfig:
    def test_existing_source(self):
        config = {"sources": {"xnat": {"host": "https://x.org"}}}
        assert get_source_config(config, "xnat") == {"host": "https://x.org"}

    def test_missing_source(self):
        config = {"sources": {"xnat": {"host": "https://x.org"}}}
        assert get_source_config(config, "redcap") == {}

    def test_no_sources_key(self):
        assert get_source_config({}, "xnat") == {}


class TestGetDestinationConfig:
    def test_existing_destination(self):
        config = {"destinations": {"xnat": {"pad_width": 8}}}
        assert get_destination_config(config, "xnat") == {"pad_width": 8}

    def test_missing_destination(self):
        config = {"destinations": {"xnat": {}}}
        assert get_destination_config(config, "labkey") == {}


class TestGetMappingConfig:
    def test_returns_mapping(self):
        config = {"mapping": {"id_field": "record_id", "file": "map.csv"}}
        assert get_mapping_config(config) == {"id_field": "record_id", "file": "map.csv"}

    def test_no_mapping(self):
        assert get_mapping_config({}) == {}


class TestGetRedcapToBidsConfig:
    def test_returns_config(self):
        config = {"redcap_to_bids": {"participants": {"age": "age"}}}
        assert get_redcap_to_bids_config(config) == {"participants": {"age": "age"}}

    def test_no_config(self):
        assert get_redcap_to_bids_config({}) == {}
