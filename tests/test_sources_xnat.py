"""Tests for bidssync.sources.xnat module."""

from unittest.mock import MagicMock, patch

import pytest

from bidssync.bids import XNATFileInfo
from bidssync.nsessions import XNATConnection
from bidssync.sources.xnat import (
    DownloadTask,
    authenticate,
    get_resources,
    get_sessions,
    get_subject_label,
    list_resource_files,
    logout,
)


class TestAuthenticate:
    def test_authenticate_success(self):
        with patch("bidssync.sources.xnat.requests.post") as mock_post:
            mock_resp = MagicMock()
            mock_resp.text = "  JSESSIONID_VALUE  \n"
            mock_resp.raise_for_status = MagicMock()
            mock_post.return_value = mock_resp

            conn = authenticate("https://xnat.example.org/", "user", "pass")
            assert conn.host == "https://xnat.example.org"
            assert conn.jsessionid == "JSESSIONID_VALUE"
            mock_post.assert_called_once()

    def test_strips_trailing_slash(self):
        with patch("bidssync.sources.xnat.requests.post") as mock_post:
            mock_resp = MagicMock()
            mock_resp.text = "SID"
            mock_resp.raise_for_status = MagicMock()
            mock_post.return_value = mock_resp

            conn = authenticate("https://xnat.example.org///", "u", "p")
            assert conn.host == "https://xnat.example.org"


class TestGetSessions:
    def test_returns_results(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "ResultSet": {"Result": [{"ID": "E1", "label": "sess1"}]}
        }
        mock_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            result = get_sessions(conn, "PROJ")
            assert len(result) == 1
            assert result[0]["ID"] == "E1"


class TestGetSubjectLabel:
    def test_returns_label(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "items": [{"data_fields": {"label": "SUBJ001"}}]
        }
        mock_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            assert get_subject_label(conn, "XID123") == "SUBJ001"

    def test_fallback_to_id(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"items": []}
        mock_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            assert get_subject_label(conn, "XID123") == "XID123"


class TestListResourceFiles:
    def test_parses_files(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "ResultSet": {"Result": [
                {"URI": "/data/experiments/E1/resources/BIDS/files/sub-01/T1.nii", "Size": "1234"},
                {"URI": "/data/experiments/E1/resources/BIDS/files/sub-01/bold.nii", "Size": "5678"},
            ]}
        }
        mock_resp.raise_for_status = MagicMock()
        mock_session.get.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            files = list_resource_files(conn, "E1", "BIDS")
            assert len(files) == 2
            assert files[0].path == "sub-01/T1.nii"
            assert files[0].size == 1234


class TestLogout:
    def test_logout_success(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        with patch.object(conn, "get_session", return_value=mock_session):
            logout(conn)
            mock_session.delete.assert_called_once()

    def test_logout_failure_warns(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_session.delete.side_effect = Exception("network error")
        with patch.object(conn, "get_session", return_value=mock_session):
            # Should not raise
            logout(conn)
