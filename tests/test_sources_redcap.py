"""Tests for bidssync.sources.redcap module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from bidssync.sources.redcap import _write_tsv, pull


class TestWriteTsv:
    def test_creates_file(self, tmp_path):
        path = tmp_path / "test.tsv"
        rows = [
            {"participant_id": "sub-01", "age": "25"},
            {"participant_id": "sub-02", "age": "30"},
        ]
        written = _write_tsv(path, rows, ["participant_id", "age"])
        assert written is True
        assert path.exists()
        content = path.read_text()
        assert "participant_id\tage" in content
        assert "sub-01\t25" in content

    def test_no_change_returns_false(self, tmp_path):
        path = tmp_path / "test.tsv"
        rows = [{"participant_id": "sub-01", "age": "25"}]
        _write_tsv(path, rows, ["participant_id", "age"])
        # Write again with same content
        written = _write_tsv(path, rows, ["participant_id", "age"])
        assert written is False

    def test_creates_parent_dirs(self, tmp_path):
        path = tmp_path / "a" / "b" / "test.tsv"
        rows = [{"participant_id": "sub-01"}]
        _write_tsv(path, rows, ["participant_id"])
        assert path.exists()


class TestPull:
    def _mock_records(self):
        return [
            {"record_id": "01", "age_at_scan": "25", "sex": "M", "phq9_total": "5", "phq9_q1": "1", "phq9_q2": "2"},
            {"record_id": "02", "age_at_scan": "30", "sex": "F", "phq9_total": "10", "phq9_q1": "3", "phq9_q2": "4"},
        ]

    @patch("bidssync.sources.redcap._export_records")
    def test_dry_run(self, mock_export, tmp_path, capsys):
        mock_export.return_value = self._mock_records()

        result = pull(
            url="https://redcap.example.org/api/",
            token="tok",
            output_dir=tmp_path,
            id_field="record_id",
            participants_mapping={"age_at_scan": "age", "sex": "sex"},
            phenotype_mapping={"phq9": ["phq9_total", "phq9_q1", "phq9_q2"]},
            dry_run=True,
        )

        captured = capsys.readouterr()
        assert "DRY RUN" in captured.out
        assert "2 subjects" in captured.out
        # No files should be written
        assert not (tmp_path / "participants.tsv").exists()

    @patch("bidssync.sources.redcap._export_records")
    def test_writes_participants_tsv(self, mock_export, tmp_path):
        mock_export.return_value = self._mock_records()

        result = pull(
            url="https://redcap.example.org/api/",
            token="tok",
            output_dir=tmp_path,
            id_field="record_id",
            participants_mapping={"age_at_scan": "age", "sex": "sex"},
        )

        assert "participants.tsv" in result["written"]
        content = (tmp_path / "participants.tsv").read_text()
        assert "participant_id\tage\tsex" in content
        assert "sub-01\t25\tM" in content
        assert "sub-02\t30\tF" in content

    @patch("bidssync.sources.redcap._export_records")
    def test_writes_phenotype_tsv(self, mock_export, tmp_path):
        mock_export.return_value = self._mock_records()

        result = pull(
            url="https://redcap.example.org/api/",
            token="tok",
            output_dir=tmp_path,
            id_field="record_id",
            phenotype_mapping={"phq9": ["phq9_total", "phq9_q1"]},
        )

        assert "phenotype/phq9.tsv" in result["written"]
        content = (tmp_path / "phenotype" / "phq9.tsv").read_text()
        assert "participant_id\tphq9_total\tphq9_q1" in content

    @patch("bidssync.sources.redcap._export_records")
    def test_delta_unchanged(self, mock_export, tmp_path):
        mock_export.return_value = self._mock_records()

        # Write once
        pull(
            url="https://redcap.example.org/api/",
            token="tok",
            output_dir=tmp_path,
            id_field="record_id",
            participants_mapping={"age_at_scan": "age"},
        )

        # Write again (same content)
        result = pull(
            url="https://redcap.example.org/api/",
            token="tok",
            output_dir=tmp_path,
            id_field="record_id",
            participants_mapping={"age_at_scan": "age"},
            delta=True,
        )
        assert "participants.tsv" in result["skipped"]
