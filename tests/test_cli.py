"""Tests for bidssync.cli module."""

import sys
from unittest.mock import patch

import pytest

from bidssync.cli import main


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
