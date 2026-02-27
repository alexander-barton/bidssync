"""Subject ID mapping across systems (CSV + config-driven)."""

import csv
import re
from pathlib import Path

# BIDS modality -> XNAT scan type
MODALITY_SCANTYPE = {
    "anat": "MR",
    "func": "MR",
    "dwi": "MR",
    "fmap": "MR",
    "perf": "MR",
    "eeg": "EEG",
    "pet": "PET",
}


def load_mapping(csv_path: str | Path) -> dict[tuple[str, str], tuple[str, str]]:
    """
    Parse CSV mapping file.

    CSV columns: bids_subject, bids_session, xnat_subject, xnat_session
    Returns dict keyed by (bids_subject, bids_session).
    """
    mapping: dict[tuple[str, str], tuple[str, str]] = {}
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = (row["bids_subject"], row["bids_session"])
            val = (row["xnat_subject"], row["xnat_session"])
            mapping[key] = val
    return mapping


def detect_scantype(bids_dir: Path, subject: str, session: str) -> str:
    """
    Detect XNAT scan type from BIDS modality directories.

    Scans the session folder for modality dirs and returns the appropriate
    scan type. Defaults to MR if ambiguous or no modalities found.
    """
    session_dir = bids_dir / subject / session
    if not session_dir.is_dir():
        return "MR"

    found_types: set[str] = set()
    for child in session_dir.iterdir():
        if child.is_dir() and child.name in MODALITY_SCANTYPE:
            found_types.add(MODALITY_SCANTYPE[child.name])

    if len(found_types) == 1:
        return found_types.pop()

    # Ambiguous or empty -> default MR
    return "MR"


def resolve_xnat_session(
    project: str,
    bids_subject: str,
    bids_session: str,
    scantype: str,
    pad_width: int,
    mapping: dict[tuple[str, str], tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """
    Map BIDS subject/session to XNAT subject/session labels.

    Returns (xnat_subject, xnat_session).

    Convention: sub-NN / ses-MM -> subject=ZEROPAD(NN), session={PROJECT}_{ZEROPAD(NN)}_MM_SE01_{SCANTYPE}
    """
    if mapping:
        key = (bids_subject, bids_session)
        if key in mapping:
            return mapping[key]

    # Extract numeric part from sub-NN
    sub_match = re.search(r"sub-(\w+)", bids_subject)
    sub_num = sub_match.group(1) if sub_match else bids_subject.replace("sub-", "")

    # Zero-pad if numeric
    if sub_num.isdigit():
        xnat_subject = sub_num.zfill(pad_width)
    else:
        xnat_subject = sub_num

    # Extract session number from ses-MM
    ses_match = re.search(r"ses-(\w+)", bids_session)
    ses_num = ses_match.group(1) if ses_match else bids_session.replace("ses-", "")

    xnat_session = f"{project}_{xnat_subject}_{ses_num}_SE01_{scantype}"
    return xnat_subject, xnat_session
