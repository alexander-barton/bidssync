"""Tests for bidssync.bids module."""

import io
import zipfile
from pathlib import Path

from bidssync.bids import (
    BIDS_IGNORE_FOLDERS,
    ExtractionResult,
    XNATFileInfo,
    _find_derivative_root,
    _find_subject_in_path,
    check_resource_on_disk,
    extract_bids_resource,
    extract_derivative_resource,
    parse_bids_path,
    preview_bids_structure,
)


class TestParseBidsPath:
    def test_standard_bids_path(self):
        parts = ("sub-01", "ses-01", "anat", "sub-01_ses-01_T1w.nii.gz")
        start, subj, sess = parse_bids_path(parts)
        assert start == 0
        assert subj == "sub-01"
        assert sess == "ses-01"

    def test_with_xnat_prefix(self):
        parts = ("SESSION_LABEL", "BIDS", "sub-01", "ses-02", "func", "bold.nii.gz")
        start, subj, sess = parse_bids_path(parts)
        assert start == 2
        assert subj == "sub-01"
        assert sess == "ses-02"

    def test_no_session(self):
        # parse_bids_path finds the last sub-* prefix, so sub-01_T1w.nii.gz matches
        parts = ("sub-01", "anat", "sub-01_T1w.nii.gz")
        start, subj, sess = parse_bids_path(parts)
        # The filename sub-01_T1w.nii.gz starts with "sub-", so it overwrites
        assert start == 2
        assert subj == "sub-01_T1w.nii.gz"
        assert sess is None

    def test_no_session_without_filename_match(self):
        parts = ("sub-01", "anat", "T1w.nii.gz")
        start, subj, sess = parse_bids_path(parts)
        assert start == 0
        assert subj == "sub-01"
        assert sess is None

    def test_ignored_folder(self):
        for folder in BIDS_IGNORE_FOLDERS:
            parts = (folder, "sub-01", "file.nii")
            start, subj, sess = parse_bids_path(parts)
            assert start is None
            assert subj is None

    def test_ignored_root_extension(self):
        parts = ("something.log",)
        start, subj, sess = parse_bids_path(parts)
        assert start is None

    def test_no_subject(self):
        parts = ("dataset_description.json",)
        start, subj, sess = parse_bids_path(parts)
        assert subj is None
        # Not ignored because .json is not in ignored extensions
        assert start is None

    def test_empty_parts(self):
        start, subj, sess = parse_bids_path(())
        assert start is None
        assert subj is None
        assert sess is None


class TestFindDerivativeRoot:
    def test_standard_derivative(self):
        paths = [
            "SESSION/FMRIPREP/sub-01/ses-01/anat/T1.nii",
            "SESSION/FMRIPREP/sub-01/ses-01/func/bold.nii",
        ]
        assert _find_derivative_root(paths, "FMRIPREP") == 2

    def test_sourcedata_marker(self):
        paths = [
            "SESSION/FMRIPREP/sourcedata/freesurfer/sub-01/stats.csv",
        ]
        assert _find_derivative_root(paths, "FMRIPREP") == 2

    def test_logs_marker(self):
        paths = ["PREFIX/DERIV/logs/something.txt"]
        assert _find_derivative_root(paths, "DERIV") == 2

    def test_fallback(self):
        paths = ["a/b/c/d.txt"]
        assert _find_derivative_root(paths, "DERIV") == 2


class TestFindSubjectInPath:
    def test_finds_subject_and_session(self):
        parts = ("sourcedata", "freesurfer", "sub-01", "ses-02", "stats.csv")
        subj, sess = _find_subject_in_path(parts)
        assert subj == "sub-01"
        assert sess == "ses-02"

    def test_subject_only(self):
        parts = ("sub-03", "anat", "T1.nii")
        subj, sess = _find_subject_in_path(parts)
        assert subj == "sub-03"
        assert sess is None

    def test_no_subject(self):
        parts = ("logs", "something.log")
        subj, sess = _find_subject_in_path(parts)
        assert subj is None
        assert sess is None


class TestPreviewBidsStructure:
    def test_raw_bids(self):
        paths = [
            "sub-01/ses-01/anat/T1w.nii",
            "sub-01/ses-01/func/bold.nii",
            "sub-02/ses-01/anat/T1w.nii",
        ]
        subjects, sessions, mods, top = preview_bids_structure(paths)
        assert subjects == {"sub-01", "sub-02"}
        assert sessions == {"ses-01"}
        assert "anat" in mods["sub-01/ses-01"]
        assert "func" in mods["sub-01/ses-01"]

    def test_derivative(self):
        paths = [
            "SESSION/FMRIPREP/sub-01/ses-01/anat/T1.nii",
            "SESSION/FMRIPREP/sourcedata/something.txt",
        ]
        subjects, sessions, mods, top = preview_bids_structure(
            paths, is_derivative=True, resource_label="FMRIPREP"
        )
        assert "sub-01" in subjects
        assert "sourcedata" in top


def _make_zip(file_dict: dict[str, bytes]) -> bytes:
    """Helper to create a zip in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in file_dict.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestExtractBidsResource:
    def test_basic_extraction(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/BIDS/sub-01/ses-01/anat/T1w.nii": b"data1",
            "SESSION/BIDS/sub-01/ses-01/func/bold.nii": b"data2",
        })
        result = extract_bids_resource(zip_data, tmp_path)
        assert result.file_count == 2
        assert "sub-01" in result.bids_subjects
        assert "ses-01" in result.bids_sessions
        assert (tmp_path / "sub-01" / "ses-01" / "anat" / "T1w.nii").exists()

    def test_subject_filter(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/BIDS/sub-01/ses-01/anat/T1w.nii": b"data1",
            "SESSION/BIDS/sub-02/ses-01/anat/T1w.nii": b"data2",
        })
        result = extract_bids_resource(zip_data, tmp_path, bids_subjects_filter={"sub-01"})
        assert result.file_count == 1
        assert "sub-01" in result.bids_subjects
        assert "sub-02" not in result.bids_subjects

    def test_session_filter(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/BIDS/sub-01/ses-01/anat/T1w.nii": b"data1",
            "SESSION/BIDS/sub-01/ses-02/anat/T1w.nii": b"data2",
        })
        result = extract_bids_resource(zip_data, tmp_path, bids_sessions_filter={"ses-01"})
        assert result.file_count == 1
        assert "ses-01" in result.bids_sessions
        assert "ses-02" not in result.bids_sessions

    def test_ignores_folders(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/BIDS/tmp_dcm2bids/log.txt": b"log",
            "SESSION/BIDS/sub-01/ses-01/anat/T1w.nii": b"data",
        })
        result = extract_bids_resource(zip_data, tmp_path)
        assert result.file_count == 1


class TestExtractDerivativeResource:
    def test_basic_extraction(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/FMRIPREP/sub-01/ses-01/anat/T1.nii": b"data",
            "SESSION/FMRIPREP/sourcedata/something.txt": b"src",
        })
        result = extract_derivative_resource(zip_data, tmp_path, "FMRIPREP")
        assert result.file_count == 2
        deriv_dir = tmp_path / "derivatives" / "fmriprep"
        assert (deriv_dir / "sub-01" / "ses-01" / "anat" / "T1.nii").exists()
        assert (deriv_dir / "sourcedata" / "something.txt").exists()

    def test_subject_filter(self, tmp_path):
        zip_data = _make_zip({
            "SESSION/FMRIPREP/sub-01/ses-01/T1.nii": b"data1",
            "SESSION/FMRIPREP/sub-02/ses-01/T1.nii": b"data2",
            "SESSION/FMRIPREP/sourcedata/shared.txt": b"shared",
        })
        result = extract_derivative_resource(
            zip_data, tmp_path, "FMRIPREP", bids_subjects_filter={"sub-01"}
        )
        # sub-01 + shared (no subject in path)
        assert "sub-01" in result.bids_subjects
        assert "sub-02" not in result.bids_subjects


class TestCheckResourceOnDisk:
    def test_all_present(self, tmp_path):
        # Create the expected files
        bids_path = tmp_path / "sub-01" / "ses-01" / "anat" / "T1w.nii"
        bids_path.parent.mkdir(parents=True)
        bids_path.write_bytes(b"x" * 100)

        xnat_files = [
            XNATFileInfo(path="sub-01/ses-01/anat/T1w.nii", size=100),
        ]
        all_present, present, total = check_resource_on_disk(
            xnat_files, tmp_path, is_derivative=False, resource_label="BIDS"
        )
        assert all_present is True
        assert present == 1
        assert total == 1

    def test_missing_file(self, tmp_path):
        xnat_files = [
            XNATFileInfo(path="sub-01/ses-01/anat/T1w.nii", size=100),
        ]
        all_present, present, total = check_resource_on_disk(
            xnat_files, tmp_path, is_derivative=False, resource_label="BIDS"
        )
        assert all_present is False
        assert present == 0
        assert total == 1

    def test_size_mismatch(self, tmp_path):
        bids_path = tmp_path / "sub-01" / "ses-01" / "anat" / "T1w.nii"
        bids_path.parent.mkdir(parents=True)
        bids_path.write_bytes(b"x" * 50)  # Wrong size

        xnat_files = [
            XNATFileInfo(path="sub-01/ses-01/anat/T1w.nii", size=100),
        ]
        all_present, _, _ = check_resource_on_disk(
            xnat_files, tmp_path, is_derivative=False, resource_label="BIDS"
        )
        assert all_present is False
