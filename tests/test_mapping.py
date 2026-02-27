"""Tests for bidssync.mapping module."""

from pathlib import Path

from bidssync.mapping import (
    MODALITY_SCANTYPE,
    detect_scantype,
    load_mapping,
    resolve_xnat_session,
)


class TestLoadMapping:
    def test_loads_csv(self, tmp_path):
        csv_file = tmp_path / "mapping.csv"
        csv_file.write_text(
            "bids_subject,bids_session,xnat_subject,xnat_session\n"
            "sub-01,ses-01,00000001,PROJ_00000001_01_SE01_MR\n"
            "sub-02,ses-01,00000002,PROJ_00000002_01_SE01_MR\n"
        )
        mapping = load_mapping(csv_file)
        assert mapping[("sub-01", "ses-01")] == ("00000001", "PROJ_00000001_01_SE01_MR")
        assert mapping[("sub-02", "ses-01")] == ("00000002", "PROJ_00000002_01_SE01_MR")
        assert len(mapping) == 2


class TestDetectScantype:
    def test_single_modality_mr(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01" / "anat").mkdir(parents=True)
        assert detect_scantype(tmp_path, "sub-01", "ses-01") == "MR"

    def test_single_modality_eeg(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01" / "eeg").mkdir(parents=True)
        assert detect_scantype(tmp_path, "sub-01", "ses-01") == "EEG"

    def test_multiple_mr_modalities(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01" / "anat").mkdir(parents=True)
        (tmp_path / "sub-01" / "ses-01" / "func").mkdir(parents=True)
        # Both map to MR, so result is MR
        assert detect_scantype(tmp_path, "sub-01", "ses-01") == "MR"

    def test_ambiguous_defaults_mr(self, tmp_path):
        (tmp_path / "sub-01" / "ses-01" / "anat").mkdir(parents=True)
        (tmp_path / "sub-01" / "ses-01" / "eeg").mkdir(parents=True)
        # MR + EEG = ambiguous -> MR
        assert detect_scantype(tmp_path, "sub-01", "ses-01") == "MR"

    def test_missing_dir_defaults_mr(self, tmp_path):
        assert detect_scantype(tmp_path, "sub-01", "ses-01") == "MR"


class TestResolveXnatSession:
    def test_numeric_subject(self):
        subj, sess = resolve_xnat_session("PROJ", "sub-01", "ses-01", "MR", 8)
        assert subj == "00000001"
        assert sess == "PROJ_00000001_01_SE01_MR"

    def test_alpha_subject(self):
        subj, sess = resolve_xnat_session("PROJ", "sub-ABC", "ses-02", "MR", 8)
        assert subj == "ABC"
        assert sess == "PROJ_ABC_02_SE01_MR"

    def test_custom_pad_width(self):
        subj, sess = resolve_xnat_session("PROJ", "sub-5", "ses-01", "MR", 4)
        assert subj == "0005"

    def test_mapping_override(self):
        mapping = {("sub-01", "ses-01"): ("CUSTOM_SUBJ", "CUSTOM_SESS")}
        subj, sess = resolve_xnat_session("PROJ", "sub-01", "ses-01", "MR", 8, mapping)
        assert subj == "CUSTOM_SUBJ"
        assert sess == "CUSTOM_SESS"

    def test_mapping_miss_falls_through(self):
        mapping = {("sub-99", "ses-99"): ("X", "Y")}
        subj, sess = resolve_xnat_session("PROJ", "sub-01", "ses-01", "MR", 8, mapping)
        assert subj == "00000001"

    def test_eeg_scantype(self):
        subj, sess = resolve_xnat_session("PROJ", "sub-01", "ses-01", "EEG", 8)
        assert sess == "PROJ_00000001_01_SE01_EEG"
