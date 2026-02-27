"""Tests for bidssync.auth module."""

import os
from unittest.mock import patch

from bidssync.auth import get_credential


class TestGetCredential:
    def test_from_env_var(self):
        with patch.dict(os.environ, {"BIDSSYNC_XNAT_PASSWORD": "secret123"}):
            result = get_credential("xnat", "password", "XNAT password")
            assert result == "secret123"

    def test_env_var_case_insensitive_service(self):
        with patch.dict(os.environ, {"BIDSSYNC_REDCAP_TOKEN": "tok456"}):
            result = get_credential("redcap", "token", "REDCap token")
            assert result == "tok456"

    def test_falls_back_to_prompt(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("BIDSSYNC_")}
        with patch.dict(os.environ, env, clear=True):
            with patch("bidssync.auth.getpass.getpass", return_value="prompted_pw"):
                result = get_credential("xnat", "password", "XNAT password")
                assert result == "prompted_pw"

    def test_prompt_label(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("BIDSSYNC_")}
        with patch.dict(os.environ, env, clear=True):
            with patch("bidssync.auth.getpass.getpass", return_value="x") as mock_getpass:
                get_credential("xnat", "password", "My custom label")
                mock_getpass.assert_called_once_with("My custom label: ")
