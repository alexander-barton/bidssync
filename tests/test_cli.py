"""Tests for bidssync.cli module."""

import logging
import sys
from unittest.mock import patch

import pytest

from bidssync.cli import _setup_logging, main


class TestCLI:
    def test_no_args_shows_help(self, capsys):
        with patch.object(sys, "argv", ["bidssync"]):
            with pytest.raises(SystemExit, match="1"):
                main()

    def test_pull_no_source_shows_help(self, capsys):
        with patch.object(sys, "argv", ["bidssync", "pull"]):
            with pytest.raises(SystemExit, match="1"):
                main()

    def test_push_no_destination_shows_help(self, capsys):
        with patch.object(sys, "argv", ["bidssync", "push"]):
            with pytest.raises(SystemExit, match="1"):
                main()

    def test_pull_xnat_missing_host(self):
        with patch.object(sys, "argv", ["bidssync", "pull", "xnat", "--project", "P"]):
            with patch("bidssync.cli.get_credential", return_value="x"):
                with pytest.raises(SystemExit, match="--host is required"):
                    main()

    def test_pull_xnat_missing_project(self):
        with patch.object(sys, "argv", ["bidssync", "pull", "xnat", "--host", "https://x.org"]):
            with patch("bidssync.cli.get_credential", return_value="x"):
                with pytest.raises(SystemExit, match="--project is required"):
                    main()

    def test_pull_xnat_calls_pull(self):
        with patch.object(sys, "argv", [
            "bidssync", "pull", "xnat",
            "--host", "https://x.org",
            "--project", "PROJ",
            "--output", "/tmp/bids",
            "-u", "user", "-p", "pass",
            "--dry-run",
        ]):
            with patch("bidssync.cli.get_credential", return_value="x"):
                with patch("bidssync.sources.xnat.pull", return_value={"success": [], "failed": []}) as mock_pull:
                    main()
                    mock_pull.assert_called_once()
                    call_kwargs = mock_pull.call_args[1]
                    assert call_kwargs["host"] == "https://x.org"
                    assert call_kwargs["project"] == "PROJ"
                    assert call_kwargs["dry_run"] is True

    def test_pull_xnat_with_config(self, tmp_path):
        config_file = tmp_path / "bidssync.yaml"
        config_file.write_text(
            "bids_dir: /tmp/bids\n"
            "sources:\n"
            "  xnat:\n"
            "    host: https://config.org\n"
            "    project: CONFIGPROJ\n"
            "    bids_resource: MYBIDS\n"
            "    derivatives:\n"
            "      - FMRIPREP\n"
        )
        with patch.object(sys, "argv", [
            "bidssync", "pull", "xnat",
            "--config", str(config_file),
            "-u", "user", "-p", "pass",
            "--dry-run",
        ]):
            with patch("bidssync.sources.xnat.pull", return_value={"success": [], "failed": []}) as mock_pull:
                main()
                call_kwargs = mock_pull.call_args[1]
                assert call_kwargs["host"] == "https://config.org"
                assert call_kwargs["project"] == "CONFIGPROJ"
                assert call_kwargs["bids_resource"] == "MYBIDS"
                assert call_kwargs["derivatives"] == ["FMRIPREP"]

    def test_cli_args_override_config(self, tmp_path):
        config_file = tmp_path / "bidssync.yaml"
        config_file.write_text(
            "bids_dir: /tmp/bids\n"
            "sources:\n"
            "  xnat:\n"
            "    host: https://config.org\n"
            "    project: CONFIGPROJ\n"
        )
        with patch.object(sys, "argv", [
            "bidssync", "pull", "xnat",
            "--config", str(config_file),
            "--host", "https://override.org",
            "-u", "user", "-p", "pass",
            "--dry-run",
        ]):
            with patch("bidssync.sources.xnat.pull", return_value={"success": [], "failed": []}) as mock_pull:
                main()
                call_kwargs = mock_pull.call_args[1]
                assert call_kwargs["host"] == "https://override.org"

    def test_push_xnat_calls_push(self):
        with patch.object(sys, "argv", [
            "bidssync", "push", "xnat",
            "--host", "https://x.org",
            "--project", "PROJ",
            "--bids-dir", "/tmp/bids",
            "-u", "user", "-p", "pass",
            "--dry-run",
        ]):
            with patch("bidssync.cli.get_credential", return_value="x"):
                with patch("bidssync.destinations.xnat.push", return_value={"success": [], "failed": []}) as mock_push:
                    main()
                    mock_push.assert_called_once()

    def test_pull_redcap_calls_pull(self):
        with patch.object(sys, "argv", [
            "bidssync", "pull", "redcap",
            "--url", "https://redcap.example.org/api/",
            "--token", "mytoken",
            "--output", "/tmp/bids",
            "--dry-run",
        ]):
            with patch("bidssync.sources.redcap.pull", return_value={"written": [], "skipped": []}) as mock_pull:
                main()
                mock_pull.assert_called_once()
                call_kwargs = mock_pull.call_args[1]
                assert call_kwargs["url"] == "https://redcap.example.org/api/"
                assert call_kwargs["token"] == "mytoken"


class TestSetupLogging:
    def setup_method(self):
        # Force-reset root logger so basicConfig takes effect
        root = logging.getLogger()
        root.handlers.clear()
        root.manager.loggerClass = None
        logging.root.handlers = []

    def teardown_method(self):
        root = logging.getLogger()
        root.handlers.clear()
        root.setLevel(logging.WARNING)

    def test_default_is_warning(self):
        _setup_logging(verbose=0, log_file=None)
        root = logging.getLogger()
        assert root.level == logging.WARNING

    def test_v_is_info(self):
        _setup_logging(verbose=1, log_file=None)
        root = logging.getLogger()
        assert root.level == logging.INFO

    def test_vv_is_debug(self):
        _setup_logging(verbose=2, log_file=None)
        root = logging.getLogger()
        assert root.level == logging.DEBUG

    def test_vvv_is_debug_with_extended_format(self):
        _setup_logging(verbose=3, log_file=None)
        root = logging.getLogger()
        assert root.level == logging.DEBUG
        handler = root.handlers[0]
        assert "threadName" in handler.formatter._fmt
        assert "name" in handler.formatter._fmt

    def test_verbose_flag_counts(self):
        """Test that -v/-vv/-vvv are parsed as count 1/2/3."""
        import argparse
        from bidssync.cli import _add_common_args

        parser = argparse.ArgumentParser()
        _add_common_args(parser)

        args = parser.parse_args([])
        assert args.verbose == 0

        args = parser.parse_args(["-v"])
        assert args.verbose == 1

        args = parser.parse_args(["-vv"])
        assert args.verbose == 2

        args = parser.parse_args(["-vvv"])
        assert args.verbose == 3
