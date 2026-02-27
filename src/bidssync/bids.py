"""BIDS path parsing, extraction, and directory structure logic."""

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

# Folders to ignore when extracting BIDS data
BIDS_IGNORE_FOLDERS = {"tmp_dcm2bids", "sourcedata", "code", ".git"}

# File extensions to ignore at BIDS root (outside sub-* folders)
BIDS_IGNORE_ROOT_EXTENSIONS = {".log"}


@dataclass
class XNATFileInfo:
    """File info from an XNAT resource listing."""
    path: str
    size: int


@dataclass
class ExtractionResult:
    """Result of extracting a resource."""
    file_count: int
    bids_subjects: set[str]
    bids_sessions: set[str]


def parse_bids_path(parts: tuple[str, ...]) -> tuple[int | None, str | None, str | None]:
    """
    Parse path parts to find BIDS subject and session.

    Returns (bids_start_index, subject_id, session_id).
    Returns (None, None, None) if path should be ignored.
    session_id may be None if not present.
    """
    # Skip paths containing ignored folders
    for part in parts:
        if part in BIDS_IGNORE_FOLDERS:
            return None, None, None

    bids_start = None
    subject_id = None
    session_id = None

    for i, part in enumerate(parts):
        if part.startswith("sub-"):
            bids_start = i
            subject_id = part
        elif part.startswith("ses-") and subject_id is not None:
            session_id = part
            break

    # If no sub-* found, check if it's a root-level file we should ignore
    if subject_id is None and parts:
        filename = parts[-1]
        for ext in BIDS_IGNORE_ROOT_EXTENSIONS:
            if filename.endswith(ext):
                return None, None, None

    return bids_start, subject_id, session_id


def _find_derivative_root(zip_paths: list[str], resource_label: str) -> int:
    """
    Determine how many path components to strip from the XNAT zip prefix.

    XNAT zips derivative resources as:
        <session_label>/<RESOURCE_LABEL>/sub-01/...
        <session_label>/<RESOURCE_LABEL>/sourcedata/...

    Returns the number of prefix components to strip.
    """
    # Known top-level folders/files in a derivative resource
    derivative_markers = {"sub-", "sourcedata", "logs", "dataset_description.json", "log"}

    for path in zip_paths:
        parts = Path(path).parts
        for i, part in enumerate(parts):
            if any(part.startswith(m) if m.endswith("-") else part == m for m in derivative_markers):
                return i

    # Fallback: assume 2-level XNAT prefix (session/resource)
    return 2


def _find_subject_in_path(parts: tuple[str, ...]) -> tuple[str | None, str | None]:
    """Find any sub-* and ses-* anywhere in a path, regardless of position."""
    subject = None
    session = None
    for part in parts:
        if part.startswith("sub-") and subject is None:
            subject = part
        elif part.startswith("ses-") and subject is not None and session is None:
            session = part
    return subject, session


def preview_bids_structure(
    file_paths: list[str],
    is_derivative: bool = False,
    resource_label: str = ""
) -> tuple[set[str], set[str], dict[str, set[str]], set[str]]:
    """
    Parse file paths to determine BIDS structure.

    Returns (subjects, sessions, modalities_by_subject_session, top_level_folders).
    """
    subjects: set[str] = set()
    sessions: set[str] = set()
    modalities: dict[str, set[str]] = {}  # "sub-X/ses-Y" -> {"anat", "func", ...}
    top_level_folders: set[str] = set()

    if is_derivative:
        strip_count = _find_derivative_root(file_paths, resource_label)
    else:
        strip_count = 0

    for path in file_paths:
        parts = Path(path).parts

        if is_derivative:
            if len(parts) <= strip_count:
                continue
            content_parts = parts[strip_count:]
            subject_id, session_id = _find_subject_in_path(content_parts)

            # Track top-level derivative folders (sourcedata, sub-*, logs, etc.)
            if content_parts:
                top_level_folders.add(content_parts[0])
        else:
            _, subject_id, session_id = parse_bids_path(parts)
            content_parts = parts

        if subject_id:
            subjects.add(subject_id)
            if session_id:
                sessions.add(session_id)
                key = f"{subject_id}/{session_id}"
            else:
                key = subject_id

            # Find modality folder (anat, func, dwi, etc.)
            for part in content_parts:
                if part in {"anat", "func", "dwi", "fmap", "perf", "meg", "eeg", "ieeg", "beh"}:
                    if key not in modalities:
                        modalities[key] = set()
                    modalities[key].add(part)

    return subjects, sessions, modalities, top_level_folders


def _resolve_expected_path_bids(
    file_path: str,
    output_dir: Path
) -> Path | None:
    """Resolve where a BIDS resource file would be extracted to on disk."""
    parts = Path(file_path).parts
    bids_start, subject_id, _ = parse_bids_path(parts)
    if bids_start is None or subject_id is None:
        return None
    return output_dir / Path(*parts[bids_start:])


def _resolve_expected_path_derivative(
    file_path: str,
    output_dir: Path,
    derivative_name: str,
    strip_count: int
) -> Path | None:
    """Resolve where a derivative resource file would be extracted to on disk."""
    parts = Path(file_path).parts
    if len(parts) <= strip_count:
        return None
    content_parts = parts[strip_count:]
    return output_dir / "derivatives" / derivative_name.lower() / Path(*content_parts)


def check_resource_on_disk(
    xnat_files: list[XNATFileInfo],
    output_dir: Path,
    is_derivative: bool,
    resource_label: str
) -> tuple[bool, int, int]:
    """
    Check if a resource's files already exist on disk with correct sizes.

    Returns (all_present, present_count, total_count).
    """
    if is_derivative:
        paths = [f.path for f in xnat_files]
        strip_count = _find_derivative_root(paths, resource_label)

    missing = 0
    present = 0
    total = 0

    for f in xnat_files:
        if is_derivative:
            expected = _resolve_expected_path_derivative(
                f.path, output_dir, resource_label, strip_count
            )
        else:
            expected = _resolve_expected_path_bids(f.path, output_dir)

        if expected is None:
            # File would be skipped during extraction anyway
            continue

        total += 1
        if expected.exists() and expected.stat().st_size == f.size:
            present += 1
        else:
            missing += 1

    return missing == 0 and total > 0, present, total


def extract_bids_resource(
    zip_content: bytes,
    output_dir: Path,
    bids_subjects_filter: set[str] | None = None,
    bids_sessions_filter: set[str] | None = None
) -> ExtractionResult:
    """
    Extract BIDS resource zip to proper directory structure.

    XNAT zips typically have structure like:
        <session_label>/BIDS/sub-X/ses-Y/...

    We extract to:
        output_dir/sub-X/ses-Y/...
    """
    file_count = 0
    found_subjects: set[str] = set()
    found_sessions: set[str] = set()

    with zipfile.ZipFile(io.BytesIO(zip_content)) as zf:
        for zip_info in zf.infolist():
            if zip_info.is_dir():
                continue

            parts = Path(zip_info.filename).parts
            bids_start, subject_id, session_id = parse_bids_path(parts)

            if bids_start is None or subject_id is None:
                continue

            if bids_subjects_filter and subject_id not in bids_subjects_filter:
                continue
            if bids_sessions_filter and session_id and session_id not in bids_sessions_filter:
                continue

            found_subjects.add(subject_id)
            if session_id:
                found_sessions.add(session_id)

            relative_path = Path(*parts[bids_start:])
            target_path = output_dir / relative_path

            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(zf.read(zip_info))
            file_count += 1

    return ExtractionResult(
        file_count=file_count,
        bids_subjects=found_subjects,
        bids_sessions=found_sessions
    )


def extract_derivative_resource(
    zip_content: bytes,
    output_dir: Path,
    derivative_name: str,
    bids_subjects_filter: set[str] | None = None,
    bids_sessions_filter: set[str] | None = None
) -> ExtractionResult:
    """
    Extract derivative resource to derivatives directory.

    Output structure:
        output_dir/derivatives/<derivative_name>/sub-X/ses-Y/...
        output_dir/derivatives/<derivative_name>/sourcedata/freesurfer/sub-X/...
    """
    deriv_dir = output_dir / "derivatives" / derivative_name.lower()
    file_count = 0
    found_subjects: set[str] = set()
    found_sessions: set[str] = set()

    with zipfile.ZipFile(io.BytesIO(zip_content)) as zf:
        all_paths = [zi.filename for zi in zf.infolist() if not zi.is_dir()]
        strip_count = _find_derivative_root(all_paths, derivative_name)

        for zip_info in zf.infolist():
            if zip_info.is_dir():
                continue

            parts = Path(zip_info.filename).parts

            if len(parts) <= strip_count:
                continue

            content_parts = parts[strip_count:]
            subject_id, session_id = _find_subject_in_path(content_parts)

            if bids_subjects_filter and subject_id and subject_id not in bids_subjects_filter:
                continue
            if bids_sessions_filter and session_id and session_id not in bids_sessions_filter:
                continue

            if subject_id:
                found_subjects.add(subject_id)
            if session_id:
                found_sessions.add(session_id)

            relative_path = Path(*content_parts)
            target_path = deriv_dir / relative_path

            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(zf.read(zip_info))
            file_count += 1

    return ExtractionResult(
        file_count=file_count,
        bids_subjects=found_subjects,
        bids_sessions=found_sessions
    )
