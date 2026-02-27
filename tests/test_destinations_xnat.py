"""Tests for bidssync.destinations.xnat module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from bidssync.destinations.xnat import (
    UploadResult,
    UploadTask,
    collect_derivative_files,
    collect_files,
    create_resource,
    discover_bids_sessions,
    upload_file,
    upload_resource,
)
from bidssync.nsessions import XNATConnection


class TestDiscoverBidsSessions:
    def test_finds_pairs(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01").mkdir(parents=True)
        (tmp_path / "sub-01" / "ses-02").mkdir(parents=True)
        (tmp_path / "sub-02" / "ses-01").mkdir(parents=True)

        pairs = discover_bids_sessions(tmp_path)
        assert len(pairs) == 3
        assert ("sub-01", "ses-01") in pairs
        assert ("sub-02", "ses-01") in pairs

    def test_subject_filter(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01").mkdir(parents=True)
        (tmp_path / "sub-02" / "ses-01").mkdir(parents=True)

        pairs = discover_bids_sessions(tmp_path, subject_filter={"sub-01"})
        assert len(pairs) == 1
        assert pairs[0] == ("sub-01", "ses-01")

    def test_session_filter(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01").mkdir(parents=True)
        (tmp_path / "sub-01" / "ses-02").mkdir(parents=True)

        pairs = discover_bids_sessions(tmp_path, session_filter={"ses-02"})
        assert len(pairs) == 1
        assert pairs[0] == ("sub-01", "ses-02")

    def test_ignores_non_bids_dirs(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01").mkdir(parents=True)
        (tmp_path / "derivatives").mkdir()
        (tmp_path / "code").mkdir()

        pairs = discover_bids_sessions(tmp_path)
        assert len(pairs) == 1

    def test_empty_dir(self, tmp_path):
        pairs = discover_bids_sessions(tmp_path)
        assert pairs == []


class TestCollectFiles:
    def test_collects_recursively(self, tmp_path):
        root = tmp_path / "sub-01" / "ses-01"
        (root / "anat").mkdir(parents=True)
        (root / "anat" / "T1w.nii").write_text("data")
        (root / "func").mkdir()
        (root / "func" / "bold.nii").write_text("data")

        files = collect_files(root, tmp_path)
        assert len(files) == 2
        paths = [rel for _, rel in files]
        assert "sub-01/ses-01/anat/T1w.nii" in paths
        assert "sub-01/ses-01/func/bold.nii" in paths


class TestCollectDerivativeFiles:
    def test_session_level(self, tmp_path):
        deriv = tmp_path / "fmriprep"
        (deriv / "sub-01" / "ses-01" / "anat").mkdir(parents=True)
        (deriv / "sub-01" / "ses-01" / "anat" / "T1.nii").write_text("data")
        (deriv / "dataset_description.json").write_text("{}")

        files = collect_derivative_files(deriv, "sub-01", "ses-01")
        assert len(files) == 2
        rel_paths = [rel for _, rel in files]
        assert "sub-01/ses-01/anat/T1.nii" in rel_paths
        assert "dataset_description.json" in rel_paths

    def test_no_data_returns_empty(self, tmp_path):
        deriv = tmp_path / "fmriprep"
        deriv.mkdir()
        files = collect_derivative_files(deriv, "sub-01", "ses-01")
        assert files == []

    def test_sourcedata_included(self, tmp_path):
        deriv = tmp_path / "fmriprep"
        (deriv / "sub-01" / "ses-01").mkdir(parents=True)
        (deriv / "sub-01" / "ses-01" / "T1.nii").write_text("data")
        (deriv / "sourcedata" / "freesurfer" / "sub-01").mkdir(parents=True)
        (deriv / "sourcedata" / "freesurfer" / "sub-01" / "stats.csv").write_text("stats")

        files = collect_derivative_files(deriv, "sub-01", "ses-01")
        rel_paths = [rel for _, rel in files]
        assert "sourcedata/freesurfer/sub-01/stats.csv" in rel_paths


class TestCreateResource:
    def test_calls_put(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            create_resource(conn, "EXP1", "BIDS")
            mock_session.put.assert_called_once()


class TestUploadResource:
    def test_uploads_files(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        f1 = tmp_path / "file1.nii"
        f1.write_text("data1")
        f2 = tmp_path / "file2.nii"
        f2.write_text("data2")

        with patch.object(conn, "get_session", return_value=mock_session):
            result = upload_resource(
                conn, "EXP1", "BIDS",
                [(f1, "sub-01/file1.nii"), (f2, "sub-01/file2.nii")],
                "SESS1"
            )
            assert result.success_count == 2
            assert result.fail_count == 0
            assert result.success is True


class TestUploadResult:
    def test_success_property(self):
        r = UploadResult(xnat_session="S", resource_label="R", success_count=5, fail_count=0)
        assert r.success is True

    def test_failure_property(self):
        r = UploadResult(xnat_session="S", resource_label="R", success_count=3, fail_count=2)
        assert r.success is False
