"""REDCap API client — pull participant and phenotype data into BIDS format."""

import csv
import hashlib
import io
import logging
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _export_records(
    url: str,
    token: str,
    fields: list[str] | None = None,
    forms: list[str] | None = None,
    events: list[str] | None = None,
) -> list[dict[str, str]]:
    """Export records from REDCap via the API."""
    data: dict[str, Any] = {
        "token": token,
        "content": "record",
        "format": "json",
        "type": "flat",
        "rawOrLabel": "raw",
        "rawOrLabelHeaders": "raw",
        "exportCheckboxLabel": "false",
        "exportSurveyFields": "false",
        "exportDataAccessGroups": "false",
        "returnFormat": "json",
    }
    if fields:
        for i, f in enumerate(fields):
            data[f"fields[{i}]"] = f
    if forms:
        for i, f in enumerate(forms):
            data[f"forms[{i}]"] = f
    if events:
        for i, e in enumerate(events):
            data[f"events[{i}]"] = e

    resp = requests.post(url, data=data, timeout=60)
    resp.raise_for_status()
    return resp.json()


def _export_metadata(url: str, token: str) -> list[dict[str, str]]:
    """Export project metadata (data dictionary) from REDCap."""
    data = {
        "token": token,
        "content": "metadata",
        "format": "json",
        "returnFormat": "json",
    }
    resp = requests.post(url, data=data, timeout=60)
    resp.raise_for_status()
    return resp.json()


def _content_hash(path: Path) -> str:
    """Compute SHA-256 hash of file contents."""
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _write_tsv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> bool:
    """
    Write rows to a TSV file if content has changed.

    Returns True if the file was written (new or changed), False if unchanged.
    """
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=columns, delimiter="\t", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    new_bytes = buf.getvalue().encode()

    if path.exists():
        old_bytes = path.read_bytes()
        if old_bytes == new_bytes:
            return False

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new_bytes)
    return True


def pull(
    url: str,
    token: str,
    output_dir: Path,
    id_field: str = "record_id",
    session_field: str | None = None,
    participants_mapping: dict[str, str] | None = None,
    phenotype_mapping: dict[str, list[str]] | None = None,
    dry_run: bool = False,
    delta: bool = False,
) -> dict:
    """
    Pull data from REDCap and write BIDS participants.tsv and phenotype/ files.

    Args:
        url: REDCap API URL
        token: REDCap API token
        output_dir: BIDS root directory
        id_field: REDCap field containing subject ID
        session_field: REDCap field/event for session mapping (longitudinal)
        participants_mapping: REDCap field -> BIDS column mapping for participants.tsv
        phenotype_mapping: instrument name -> list of fields for phenotype/ TSVs
        dry_run: Show what would be written without writing
        delta: Only write files whose content has changed

    Returns:
        Dict with 'written' and 'skipped' lists.
    """
    if participants_mapping is None:
        participants_mapping = {}
    if phenotype_mapping is None:
        phenotype_mapping = {}

    output_dir = Path(output_dir)
    results: dict = {"written": [], "skipped": []}

    # Determine all fields we need to export
    all_fields = {id_field}
    if session_field:
        all_fields.add(session_field)
    all_fields.update(participants_mapping.keys())
    for fields in phenotype_mapping.values():
        all_fields.update(fields)

    logger.info(f"Exporting {len(all_fields)} fields from REDCap")
    records = _export_records(url, token, fields=sorted(all_fields))
    logger.info(f"Got {len(records)} records from REDCap")

    if dry_run:
        print("\n=== DRY RUN: REDCap Pull Preview ===\n")
        print(f"REDCap URL: {url}")
        print(f"Records: {len(records)}")
        print(f"ID field: {id_field}")

    # Build participants.tsv
    if participants_mapping:
        bids_columns = ["participant_id"] + sorted(participants_mapping.values())
        redcap_to_bids = {v: k for k, v in participants_mapping.items()}
        # Actually: participants_mapping is redcap_field -> bids_column
        # So we need redcap_field -> bids_column

        # Deduplicate by subject ID (take first record per subject)
        seen_subjects: set[str] = set()
        participant_rows: list[dict[str, str]] = []

        for record in records:
            subject_id = record.get(id_field, "")
            if not subject_id or subject_id in seen_subjects:
                continue
            seen_subjects.add(subject_id)

            row: dict[str, str] = {"participant_id": f"sub-{subject_id}"}
            for redcap_field, bids_col in participants_mapping.items():
                row[bids_col] = record.get(redcap_field, "")
            participant_rows.append(row)

        participants_path = output_dir / "participants.tsv"

        if dry_run:
            print(f"\nparticipants.tsv: {len(participant_rows)} subjects")
            print(f"  Columns: {', '.join(bids_columns)}")
            for row in participant_rows[:5]:
                print(f"  {row['participant_id']}: {dict(list(row.items())[1:])}")
            if len(participant_rows) > 5:
                print(f"  ... and {len(participant_rows) - 5} more")
        else:
            written = _write_tsv(participants_path, participant_rows, bids_columns)
            if written:
                logger.info(f"Wrote participants.tsv ({len(participant_rows)} subjects)")
                results["written"].append("participants.tsv")
            else:
                logger.info("participants.tsv unchanged")
                results["skipped"].append("participants.tsv")

    # Build phenotype/ TSVs
    if phenotype_mapping:
        phenotype_dir = output_dir / "phenotype"

        for instrument, fields in phenotype_mapping.items():
            tsv_columns = ["participant_id"] + fields
            instrument_rows: list[dict[str, str]] = []

            for record in records:
                subject_id = record.get(id_field, "")
                if not subject_id:
                    continue

                # Only include record if it has data for at least one field
                has_data = any(record.get(f, "") != "" for f in fields)
                if not has_data:
                    continue

                row = {"participant_id": f"sub-{subject_id}"}
                for f in fields:
                    row[f] = record.get(f, "")
                instrument_rows.append(row)

            tsv_path = phenotype_dir / f"{instrument}.tsv"

            if dry_run:
                print(f"\nphenotype/{instrument}.tsv: {len(instrument_rows)} records")
                print(f"  Fields: {', '.join(fields)}")
            else:
                written = _write_tsv(tsv_path, instrument_rows, tsv_columns)
                if written:
                    logger.info(
                        f"Wrote phenotype/{instrument}.tsv ({len(instrument_rows)} records)"
                    )
                    results["written"].append(f"phenotype/{instrument}.tsv")
                else:
                    logger.info(f"phenotype/{instrument}.tsv unchanged")
                    results["skipped"].append(f"phenotype/{instrument}.tsv")

    if dry_run:
        print("\n=== Summary ===")
        file_count = (1 if participants_mapping else 0) + len(phenotype_mapping)
        print(f"Files to write: {file_count}")

    return results
