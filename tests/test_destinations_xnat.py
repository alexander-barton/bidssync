"""Tests for bidssync.destinations.xnat module."""

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from bidssync.destinations.xnat import (
    DeltaResult,
    UploadResult,
    UploadTask,
    check_resource_delta_remote,
    collect_derivative_files,
    collect_files,
    create_resource,
    discover_bids_sessions,
    upload_file,
    upload_resource,
    upload_resource_zip,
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

    def test_subject_level_anat_with_sessions(self, tmp_path):
        """Cross-session outputs under sub-XX/anat/ are collected alongside session dirs."""
        deriv = tmp_path / "fmriprep"
        (deriv / "sub-01" / "anat").mkdir(parents=True)
        (deriv / "sub-01" / "anat" / "T1.nii").write_text("anat")
        (deriv / "sub-01" / "ses-01" / "func").mkdir(parents=True)
        (deriv / "sub-01" / "ses-01" / "func" / "bold.nii").write_text("bold1")
        (deriv / "sub-01" / "ses-02" / "func").mkdir(parents=True)
        (deriv / "sub-01" / "ses-02" / "func" / "bold2.nii").write_text("bold2")
        (deriv / "dataset_description.json").write_text("{}")

        # Session 1: gets ses-01 files + subject-level anat + top-level files
        files_s1 = collect_derivative_files(deriv, "sub-01", "ses-01")
        rel_s1 = [rel for _, rel in files_s1]
        assert "sub-01/ses-01/func/bold.nii" in rel_s1
        assert "sub-01/anat/T1.nii" in rel_s1
        assert "dataset_description.json" in rel_s1
        assert "sub-01/ses-02/func/bold2.nii" not in rel_s1

        # Session 2: gets ses-02 files + subject-level anat + top-level files
        files_s2 = collect_derivative_files(deriv, "sub-01", "ses-02")
        rel_s2 = [rel for _, rel in files_s2]
        assert "sub-01/ses-02/func/bold2.nii" in rel_s2
        assert "sub-01/anat/T1.nii" in rel_s2
        assert "dataset_description.json" in rel_s2
        assert "sub-01/ses-01/func/bold.nii" not in rel_s2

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
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            create_resource(conn, "EXP1", "BIDS")
            mock_session.put.assert_called_once()

    def test_409_already_exists_is_ok(self):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 409
        mock_session.put.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            create_resource(conn, "EXP1", "BIDS")  # should not raise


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


class TestUploadFileLogging:
    def test_logs_on_success(self, tmp_path, caplog):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        f = tmp_path / "test.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            with caplog.at_level(logging.DEBUG):
                upload_file(conn, "EXP1", "BIDS", "sub-01/test.nii", f)

        assert any("Uploading sub-01/test.nii" in m for m in caplog.messages)
        assert any("Uploaded sub-01/test.nii" in m for m in caplog.messages)

    def test_raises_on_http_error(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 409
        mock_resp.text = "Conflict: file exists"
        mock_resp.raise_for_status.side_effect = requests.HTTPError(response=mock_resp)
        mock_session.put.return_value = mock_resp

        f = tmp_path / "test.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            with pytest.raises(requests.HTTPError):
                upload_file(conn, "EXP1", "BIDS", "sub-01/test.nii", f)


class TestCreateResourceLogging:
    def test_logs_on_http_error(self, caplog):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"
        mock_resp.raise_for_status.side_effect = requests.HTTPError(response=mock_resp)
        mock_session.put.return_value = mock_resp

        with patch.object(conn, "get_session", return_value=mock_session):
            with caplog.at_level(logging.DEBUG):
                with pytest.raises(requests.HTTPError):
                    create_resource(conn, "EXP1", "BIDS")

        assert any("HTTP 500" in m and "creating resource BIDS" in m for m in caplog.messages)


class TestUploadResourceLogging:
    def test_logs_progress_and_timing(self, tmp_path, caplog):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            with caplog.at_level(logging.DEBUG):
                result = upload_resource(
                    conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")], "SESS1"
                )

        assert result.success_count == 1
        assert any("Finished BIDS@SESS1" in m for m in caplog.messages)

    def test_logs_http_detail_on_file_failure(self, tmp_path, caplog):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        # First put succeeds (create_resource), second fails (upload_file)
        mock_resp_ok = MagicMock()
        mock_resp_ok.raise_for_status = MagicMock()
        mock_resp_fail = MagicMock()
        mock_resp_fail.status_code = 500
        mock_resp_fail.text = "Server Error"
        mock_resp_fail.raise_for_status.side_effect = requests.HTTPError(response=mock_resp_fail)
        mock_session.put.side_effect = [mock_resp_ok, mock_resp_fail]

        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            with caplog.at_level(logging.ERROR):
                result = upload_resource(
                    conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")], "SESS1"
                )

        assert result.fail_count == 1
        # Errors list should contain HTTP status and response body
        assert any("HTTP 500" in e and "Server Error" in e for e in result.errors)
        # Log message should show which file failed with HTTP detail
        assert any(
            "sub-01/file.nii" in m and "HTTP 500" in m and "Server Error" in m
            for m in caplog.messages
        )


class TestCheckResourceDeltaRemoteLogging:
    def test_logs_warning_on_exception(self, tmp_path, caplog):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch("bidssync.destinations.xnat.list_resource_files", side_effect=Exception("network")):
            with caplog.at_level(logging.WARNING):
                result = check_resource_delta_remote(
                    conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")]
                )

        assert len(result.new_files) == 1
        assert any("Could not list remote files" in m for m in caplog.messages)

    def test_logs_delta_comparison(self, tmp_path, caplog):
        from bidssync.bids import XNATFileInfo

        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        f = tmp_path / "file.nii"
        f.write_text("data")

        mock_files = [XNATFileInfo(path="sub-01/file.nii", size=f.stat().st_size)]
        with patch("bidssync.destinations.xnat.list_resource_files", return_value=mock_files):
            with caplog.at_level(logging.DEBUG):
                result = check_resource_delta_remote(
                    conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")]
                )

        assert len(result.unchanged_files) == 1
        assert len(result.new_files) == 0
        assert len(result.changed_files) == 0
        assert any("Delta:" in m and "skip" in m for m in caplog.messages)


class TestDeltaResult:
    def test_classifies_new_changed_unchanged(self, tmp_path):
        from bidssync.bids import XNATFileInfo

        conn = XNATConnection(host="https://x.org", jsessionid="SID")

        f_new = tmp_path / "new.nii"
        f_new.write_text("new data")
        f_changed = tmp_path / "changed.nii"
        f_changed.write_text("changed data longer")
        f_same = tmp_path / "same.nii"
        f_same.write_text("same")

        local_files = [
            (f_new, "sub-01/new.nii"),
            (f_changed, "sub-01/changed.nii"),
            (f_same, "sub-01/same.nii"),
        ]

        mock_files = [
            XNATFileInfo(path="sub-01/changed.nii", size=5),  # different size
            XNATFileInfo(path="sub-01/same.nii", size=f_same.stat().st_size),
        ]

        with patch("bidssync.destinations.xnat.list_resource_files", return_value=mock_files):
            result = check_resource_delta_remote(conn, "EXP1", "BIDS", local_files)

        assert len(result.new_files) == 1
        assert result.new_files[0][1] == "sub-01/new.nii"
        assert len(result.changed_files) == 1
        assert result.changed_files[0][1] == "sub-01/changed.nii"
        assert len(result.unchanged_files) == 1
        assert result.unchanged_files[0][1] == "sub-01/same.nii"

    def test_exception_returns_all_as_new(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch("bidssync.destinations.xnat.list_resource_files", side_effect=Exception("fail")):
            result = check_resource_delta_remote(conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")])

        assert len(result.new_files) == 1
        assert len(result.changed_files) == 0
        assert len(result.unchanged_files) == 0


class TestUploadResourceZip:
    def test_zip_upload_success(self, tmp_path):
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
            result = upload_resource_zip(
                conn, "EXP1", "BIDS",
                [(f1, "sub-01/file1.nii"), (f2, "sub-01/file2.nii")],
                "SESS1",
            )

        assert result.success_count == 2
        assert result.fail_count == 0
        assert result.success is True

    def test_zip_upload_sends_extract_param(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            upload_resource_zip(conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")], "SESS1")

        # First put is create_resource, second is the zip upload
        zip_call = mock_session.put.call_args_list[1]
        assert zip_call.kwargs["params"] == {"extract": "true"}
        assert zip_call.kwargs["headers"]["Content-Type"] == "application/zip"

    def test_zip_upload_overwrite_param(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_session.put.return_value = mock_resp

        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            upload_resource_zip(
                conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")], "SESS1", overwrite=True,
            )

        zip_call = mock_session.put.call_args_list[1]
        assert zip_call.kwargs["params"] == {"extract": "true", "overwrite": "true"}

    def test_zip_upload_failure(self, tmp_path):
        conn = XNATConnection(host="https://x.org", jsessionid="SID")
        mock_session = MagicMock()
        mock_resp_ok = MagicMock()
        mock_resp_ok.raise_for_status = MagicMock()
        mock_resp_fail = MagicMock()
        mock_resp_fail.status_code = 500
        mock_resp_fail.text = "Server Error"
        mock_resp_fail.raise_for_status.side_effect = requests.HTTPError(response=mock_resp_fail)
        mock_session.put.side_effect = [mock_resp_ok, mock_resp_fail]

        f = tmp_path / "file.nii"
        f.write_text("data")

        with patch.object(conn, "get_session", return_value=mock_session):
            result = upload_resource_zip(
                conn, "EXP1", "BIDS", [(f, "sub-01/file.nii")], "SESS1",
            )

        assert result.fail_count == 1
        assert result.success_count == 0
        assert not result.success
