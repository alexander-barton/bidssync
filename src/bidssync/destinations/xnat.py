"""XNAT push logic — upload BIDS data to XNAT session-level resources."""

import io
import logging
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import requests

from bidssync.bids import XNATFileInfo
from bidssync.mapping import detect_scantype, load_mapping, resolve_xnat_session
from bidssync.nsessions import XNATConnection
from bidssync.sources.xnat import (
    authenticate,
    get_resources,
    get_sessions,
    list_resource_files,
    logout,
)

logger = logging.getLogger(__name__)


def _format_error(e: Exception) -> str:
    """Format an exception for logging, extracting HTTP detail if available."""
    if isinstance(e, requests.HTTPError) and e.response is not None:
        body = e.response.text[:500] if e.response.text else "(empty)"
        return f"HTTP {e.response.status_code}: {body}"
    return f"{type(e).__name__}: {e}"


def find_xnat_experiment_id(
    conn: XNATConnection, project: str, session_label: str
) -> str | None:
    """Find the experiment ID for a given XNAT session label."""
    sessions = get_sessions(conn, project)
    for s in sessions:
        if s.get("label") == session_label:
            return s["ID"]
    return None


def create_resource(
    conn: XNATConnection, experiment_id: str, resource_label: str
) -> None:
    """Create a resource on an XNAT experiment if it doesn't exist."""
    session = conn.get_session()
    url = f"{conn.host}/data/experiments/{experiment_id}/resources/{resource_label}"
    resp = session.put(url, timeout=30)
    if resp.status_code == 409:
        logger.debug(f"Resource {resource_label} already exists on {experiment_id}")
        return
    try:
        resp.raise_for_status()
    except requests.HTTPError:
        body = resp.text[:500] if resp.text else "(empty)"
        logger.error(f"HTTP {resp.status_code} creating resource {resource_label}: {body}")
        raise
    logger.debug(f"Created resource {resource_label} on {experiment_id}")


def upload_file(
    conn: XNATConnection,
    experiment_id: str,
    resource_label: str,
    remote_path: str,
    local_path: Path,
    overwrite: bool = False,
) -> None:
    """Upload a single file to an XNAT resource."""
    url = f"{conn.host}/data/experiments/{experiment_id}/resources/{resource_label}/files/{remote_path}"
    file_size = local_path.stat().st_size
    logger.debug(f"Uploading {remote_path} ({file_size} bytes) -> {url}")
    session = conn.get_session()
    params = {"overwrite": "true"} if overwrite else {}
    start = time.monotonic()
    with open(local_path, "rb") as f:
        resp = session.put(
            url,
            data=f,
            params=params,
            headers={"Content-Type": "application/octet-stream"},
            timeout=300,
        )
    resp.raise_for_status()
    elapsed = time.monotonic() - start
    logger.debug(f"Uploaded {remote_path} ({file_size} bytes) -> HTTP {resp.status_code} in {elapsed:.1f}s")


@dataclass
class UploadResult:
    """Result of uploading a resource."""
    xnat_session: str
    resource_label: str
    success_count: int = 0
    fail_count: int = 0
    skip_count: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return self.fail_count == 0


@dataclass
class DeltaResult:
    """Result of comparing local files against XNAT resource."""
    new_files: list[tuple[Path, str]]       # not on XNAT
    changed_files: list[tuple[Path, str]]   # size mismatch
    unchanged_files: list[tuple[Path, str]] # size matches


def upload_resource(
    conn: XNATConnection,
    experiment_id: str,
    resource_label: str,
    local_files: list[tuple[Path, str]],
    xnat_session: str,
    overwrite: bool = False,
) -> UploadResult:
    """Upload files to an XNAT resource."""
    result = UploadResult(xnat_session=xnat_session, resource_label=resource_label)
    total = len(local_files)
    total_bytes = 0

    try:
        create_resource(conn, experiment_id, resource_label)
    except Exception as e:
        result.fail_count = total
        result.errors.append(f"Failed to create resource: {_format_error(e)}")
        return result

    start = time.monotonic()
    for i, (local_path, remote_path) in enumerate(local_files, 1):
        try:
            total_bytes += local_path.stat().st_size
            upload_file(conn, experiment_id, resource_label, remote_path, local_path, overwrite=overwrite)
            result.success_count += 1
        except Exception as e:
            result.fail_count += 1
            detail = _format_error(e)
            result.errors.append(f"{remote_path}: {detail}")
            logger.error(f"Failed to upload {remote_path}: {detail}")

        if i % 50 == 0 or i == total:
            logger.info(
                f"Progress {resource_label}@{xnat_session}: "
                f"{i}/{total} files ({result.success_count} ok, {result.fail_count} failed)"
            )

    elapsed = time.monotonic() - start
    logger.info(
        f"Finished {resource_label}@{xnat_session}: "
        f"{result.success_count}/{total} files, {total_bytes} bytes in {elapsed:.1f}s"
    )
    return result


def check_resource_delta_remote(
    conn: XNATConnection,
    experiment_id: str,
    resource_label: str,
    local_files: list[tuple[Path, str]],
) -> DeltaResult:
    """
    Compare XNAT file listing against local files by size.

    Returns a DeltaResult with files categorised as new, changed, or unchanged.
    """
    try:
        xnat_files = list_resource_files(conn, experiment_id, resource_label)
    except Exception as e:
        logger.warning(
            f"Could not list remote files for {resource_label} on {experiment_id}: {e} — uploading all"
        )
        return DeltaResult(new_files=list(local_files), changed_files=[], unchanged_files=[])

    remote_by_path: dict[str, int] = {f.path: f.size for f in xnat_files}

    new_files = []
    changed_files = []
    unchanged_files = []
    for local_path, remote_path in local_files:
        local_size = local_path.stat().st_size
        remote_size = remote_by_path.get(remote_path)
        if remote_size is None:
            logger.debug(f"Delta: {remote_path} local={local_size} remote=None -> new")
            new_files.append((local_path, remote_path))
        elif remote_size != local_size:
            logger.debug(f"Delta: {remote_path} local={local_size} remote={remote_size} -> changed")
            changed_files.append((local_path, remote_path))
        else:
            logger.debug(f"Delta: {remote_path} local={local_size} remote={remote_size} -> skip")
            unchanged_files.append((local_path, remote_path))

    return DeltaResult(new_files=new_files, changed_files=changed_files, unchanged_files=unchanged_files)


def upload_resource_zip(
    conn: XNATConnection,
    experiment_id: str,
    resource_label: str,
    local_files: list[tuple[Path, str]],
    xnat_session: str,
    overwrite: bool = False,
) -> UploadResult:
    """Upload files to an XNAT resource as a single ZIP archive."""
    result = UploadResult(xnat_session=xnat_session, resource_label=resource_label)
    total = len(local_files)

    try:
        create_resource(conn, experiment_id, resource_label)
    except Exception as e:
        result.fail_count = total
        result.errors.append(f"Failed to create resource: {_format_error(e)}")
        return result

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for local_path, remote_path in local_files:
            zf.write(local_path, remote_path)
    buf.seek(0)

    url = f"{conn.host}/data/experiments/{experiment_id}/resources/{resource_label}/files"
    params: dict[str, str] = {"extract": "true"}
    if overwrite:
        params["overwrite"] = "true"

    session = conn.get_session()
    start = time.monotonic()
    try:
        resp = session.put(
            url,
            data=buf,
            params=params,
            headers={"Content-Type": "application/zip"},
            timeout=600,
        )
        resp.raise_for_status()
        result.success_count = total
    except Exception as e:
        result.fail_count = total
        result.errors.append(f"Zip upload failed: {_format_error(e)}")

    elapsed = time.monotonic() - start
    logger.info(
        f"Zip upload {resource_label}@{xnat_session}: "
        f"{result.success_count}/{total} files in {elapsed:.1f}s"
    )
    return result


def discover_bids_sessions(
    bids_dir: Path,
    subject_filter: set[str] | None = None,
    session_filter: set[str] | None = None,
) -> list[tuple[str, str]]:
    """
    Discover BIDS subject/session pairs on disk.

    Returns list of (subject, session) tuples like ("sub-01", "ses-01").
    """
    pairs = []
    for sub_dir in sorted(bids_dir.iterdir()):
        if not sub_dir.is_dir() or not sub_dir.name.startswith("sub-"):
            continue
        if subject_filter and sub_dir.name not in subject_filter:
            continue

        for ses_dir in sorted(sub_dir.iterdir()):
            if not ses_dir.is_dir() or not ses_dir.name.startswith("ses-"):
                continue
            if session_filter and ses_dir.name not in session_filter:
                continue
            pairs.append((sub_dir.name, ses_dir.name))

    return pairs


def collect_files(root: Path, base: Path) -> list[tuple[Path, str]]:
    """
    Collect all files under root, returning (absolute_path, relative_path_str) tuples.

    The relative path is relative to base.
    """
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(base)
            files.append((path, str(rel)))
    return files


def collect_derivative_files(
    deriv_dir: Path,
    bids_subject: str,
    bids_session: str | None,
) -> list[tuple[Path, str]]:
    """
    Collect all derivative files associated with a subject/session.

    Gathers files from multiple locations within a derivative directory:
    - Session dir: deriv_dir/sub-XX/ses-YY/...
    - Subject dir (session-less derivatives only): deriv_dir/sub-XX/...
    - Root-level files matching the subject (e.g., sub-XX.html)
    - sourcedata: deriv_dir/sourcedata/**/sub-XX/...

    All remote paths are relative to deriv_dir.
    """
    files: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def _add(path: Path) -> None:
        if path not in seen:
            seen.add(path)
            files.append((path, str(path.relative_to(deriv_dir))))

    subject_dir = deriv_dir / bids_subject
    has_subject_data = False

    if bids_session and (subject_dir / bids_session).is_dir():
        for path in sorted((subject_dir / bids_session).rglob("*")):
            if path.is_file():
                _add(path)
                has_subject_data = True
        # Also collect non-session children of the subject dir
        # (e.g. sub-XX/anat/ for cross-session anatomicals)
        for child in sorted(subject_dir.iterdir()):
            if child.is_dir() and not child.name.startswith("ses-"):
                for path in sorted(child.rglob("*")):
                    if path.is_file():
                        _add(path)
            elif child.is_file():
                _add(child)
    elif subject_dir.is_dir():
        has_session_dirs = any(
            d.name.startswith("ses-") for d in subject_dir.iterdir() if d.is_dir()
        )
        if not has_session_dirs:
            for path in sorted(subject_dir.rglob("*")):
                if path.is_file():
                    _add(path)
                    has_subject_data = True

    if not has_subject_data:
        return []

    sourcedata_dir = deriv_dir / "sourcedata"
    if sourcedata_dir.is_dir():
        for sub_match in sorted(sourcedata_dir.rglob(bids_subject)):
            if sub_match.is_dir():
                for path in sorted(sub_match.rglob("*")):
                    if path.is_file():
                        _add(path)
        for child in sorted(sourcedata_dir.rglob("fsaverage")):
            if child.is_dir():
                for path in sorted(child.rglob("*")):
                    if path.is_file():
                        _add(path)

    for path in sorted(deriv_dir.iterdir()):
        if path.is_file() and (
            path.name.startswith(bids_subject) or not path.name.startswith("sub-")
        ):
            _add(path)

    return sorted(files, key=lambda x: x[1])


@dataclass
class UploadTask:
    """A single resource upload task."""
    bids_subject: str
    bids_session: str
    xnat_subject: str
    xnat_session: str
    experiment_id: str
    resource_label: str
    local_files: list[tuple[Path, str]]
    overwrite: bool = False
    delta: bool = False


def process_upload(conn: XNATConnection, task: UploadTask) -> UploadResult:
    """Process a single upload task."""
    logger.info(
        f"Uploading {task.resource_label} for "
        f"{task.bids_subject}/{task.bids_session} -> "
        f"XNAT:{task.xnat_session} ({len(task.local_files)} files)"
    )
    start = time.monotonic()
    if task.delta:
        result = upload_resource(
            conn,
            task.experiment_id,
            task.resource_label,
            task.local_files,
            task.xnat_session,
            overwrite=task.overwrite,
        )
    else:
        result = upload_resource_zip(
            conn,
            task.experiment_id,
            task.resource_label,
            task.local_files,
            task.xnat_session,
            overwrite=task.overwrite,
        )
    elapsed = time.monotonic() - start
    logger.info(
        f"Completed {task.resource_label} for {task.xnat_session} in {elapsed:.1f}s: "
        f"{result.success_count} ok, {result.fail_count} failed"
    )
    return result


def push(
    host: str,
    project: str,
    bids_dir: Path,
    username: str,
    password: str,
    derivatives: list[str] | None = None,
    no_bids: bool = False,
    mapping_file: str | None = None,
    pad_width: int = 8,
    overwrite: bool = False,
    delta: bool = False,
    bids_subjects: list[str] | None = None,
    bids_sessions: list[str] | None = None,
    max_workers: int = 4,
    dry_run: bool = False,
) -> dict:
    """
    Upload BIDS data to XNAT project.

    Args:
        host: XNAT host URL
        project: XNAT project ID
        bids_dir: Local BIDS directory root
        username: XNAT username
        password: XNAT password
        derivatives: List of derivative names to upload (e.g., FMRIPREP)
        no_bids: Skip uploading raw BIDS (derivatives only)
        mapping_file: CSV mapping file path
        pad_width: Zero-pad width for subject number
        overwrite: Overwrite existing resources/files on XNAT
        delta: Only upload files missing or size-changed on XNAT (per-file)
        bids_subjects: Only upload these BIDS subjects
        bids_sessions: Only upload these BIDS sessions
        max_workers: Number of parallel upload threads
        dry_run: Show what would be uploaded

    Returns:
        Dict with 'success' and 'failed' lists.
    """
    if derivatives is None:
        derivatives = []

    bids_dir = Path(bids_dir)
    subject_filter = set(bids_subjects) if bids_subjects else None
    session_filter = set(bids_sessions) if bids_sessions else None

    mapping = load_mapping(mapping_file) if mapping_file else None

    pairs = discover_bids_sessions(bids_dir, subject_filter, session_filter)
    if not pairs:
        logger.warning("No BIDS subject/session pairs found on disk")
        return {"success": [], "failed": []}

    logger.info(f"Found {len(pairs)} BIDS subject/session pairs on disk")

    conn = authenticate(host, username, password)

    try:
        logger.info(f"Fetching existing sessions for project: {project}")
        xnat_session_list = get_sessions(conn, project)
        session_id_map: dict[str, str] = {}
        for s in xnat_session_list:
            label = s.get("label", "")
            if label:
                session_id_map[label] = s["ID"]
        logger.info(f"Found {len(session_id_map)} existing XNAT sessions")

        resource_cache: dict[str, set[str]] = {}

        def get_existing_resources(experiment_id: str) -> set[str]:
            if experiment_id not in resource_cache:
                resources = get_resources(conn, experiment_id)
                resource_cache[experiment_id] = {r["label"] for r in resources}
            return resource_cache[experiment_id]

        tasks: list[UploadTask] = []
        skipped: list[dict] = []

        # Helper to queue a resource (shared by BIDS and derivative paths)
        def _queue_resource(
            bids_subject: str,
            bids_session: str,
            xnat_subject: str,
            xnat_session: str,
            experiment_id: str,
            resource_label: str,
            local_files: list[tuple[Path, str]],
            existing_resources: set[str],
        ) -> None:
            if not local_files:
                return

            if delta:
                # Delta mode: per-file upload
                dr = check_resource_delta_remote(
                    conn, experiment_id, resource_label, local_files
                )
                upload_files = list(dr.new_files)
                if overwrite:
                    upload_files.extend(dr.changed_files)
                elif dr.changed_files:
                    for _, rp in dr.changed_files:
                        logger.warning(
                            f"Delta: {rp} size changed in {resource_label}@{xnat_session} "
                            f"— skipping (use --overwrite to upload)"
                        )
                if dr.unchanged_files:
                    logger.info(
                        f"Delta: {resource_label}@{xnat_session}: "
                        f"{len(dr.unchanged_files)} files up-to-date, "
                        f"{len(upload_files)} to upload"
                    )
                if upload_files:
                    tasks.append(UploadTask(
                        bids_subject=bids_subject,
                        bids_session=bids_session,
                        xnat_subject=xnat_subject,
                        xnat_session=xnat_session,
                        experiment_id=experiment_id,
                        resource_label=resource_label,
                        local_files=upload_files,
                        overwrite=bool(dr.changed_files) and overwrite,
                        delta=True,
                    ))
            elif overwrite:
                # Overwrite mode: zip upload everything
                tasks.append(UploadTask(
                    bids_subject=bids_subject,
                    bids_session=bids_session,
                    xnat_subject=xnat_subject,
                    xnat_session=xnat_session,
                    experiment_id=experiment_id,
                    resource_label=resource_label,
                    local_files=local_files,
                    overwrite=True,
                ))
            else:
                # Default: skip existing resources, zip upload new ones
                if resource_label in existing_resources:
                    logger.warning(
                        f"Skipping {resource_label} for {xnat_session} "
                        f"(already exists — use --overwrite or --delta)"
                    )
                    skipped.append({
                        "bids": f"{bids_subject}/{bids_session}",
                        "xnat_session": xnat_session,
                        "resource": resource_label,
                        "reason": "resource already exists",
                    })
                else:
                    tasks.append(UploadTask(
                        bids_subject=bids_subject,
                        bids_session=bids_session,
                        xnat_subject=xnat_subject,
                        xnat_session=xnat_session,
                        experiment_id=experiment_id,
                        resource_label=resource_label,
                        local_files=local_files,
                    ))

        for bids_subject, bids_session in pairs:
            scantype = detect_scantype(bids_dir, bids_subject, bids_session)
            xnat_subject, xnat_session = resolve_xnat_session(
                project, bids_subject, bids_session, scantype, pad_width, mapping
            )

            experiment_id = session_id_map.get(xnat_session)
            if experiment_id is None:
                logger.warning(
                    f"No XNAT session found for {xnat_session} "
                    f"(from {bids_subject}/{bids_session}). Skipping."
                )
                skipped.append({
                    "bids": f"{bids_subject}/{bids_session}",
                    "xnat_session": xnat_session,
                    "reason": "session not found on XNAT",
                })
                continue

            existing_resources = get_existing_resources(experiment_id)

            if not no_bids:
                session_bids_dir = bids_dir / bids_subject / bids_session
                if session_bids_dir.is_dir():
                    local_files = collect_files(session_bids_dir, bids_dir)
                    _queue_resource(
                        bids_subject, bids_session, xnat_subject, xnat_session,
                        experiment_id, "BIDS", local_files, existing_resources,
                    )

            for deriv_name in derivatives:
                deriv_dir = bids_dir / "derivatives" / deriv_name.lower()
                if not deriv_dir.is_dir():
                    logger.warning(f"Derivative directory not found: {deriv_dir}")
                    continue

                local_files = collect_derivative_files(
                    deriv_dir, bids_subject, bids_session
                )
                if not local_files:
                    logger.debug(
                        f"No derivative files for {bids_subject}/{bids_session} in {deriv_name}"
                    )
                    continue

                _queue_resource(
                    bids_subject, bids_session, xnat_subject, xnat_session,
                    experiment_id, deriv_name, local_files, existing_resources,
                )

        total_files = sum(len(t.local_files) for t in tasks)
        logger.info(f"Queued {len(tasks)} upload tasks ({total_files} files)")

        if dry_run:
            print("\n=== DRY RUN: Upload Preview ===\n")

            if skipped:
                print(f"--- Skipped ({len(skipped)}) ---\n")
                for s in skipped:
                    reason = s.get("reason", "")
                    resource = s.get("resource", "")
                    label = f" [{resource}]" if resource else ""
                    print(f"  [SKIP] {s['bids']} -> {s['xnat_session']}{label}: {reason}")
                print()

            if tasks:
                print(f"--- To upload ({len(tasks)} resources, {total_files} files) ---\n")
                for task in tasks:
                    print(
                        f"  {task.bids_subject}/{task.bids_session} -> "
                        f"XNAT:{task.xnat_session} [{task.resource_label}] "
                        f"({len(task.local_files)} files)"
                    )
            else:
                print("Nothing to upload.\n")

            print(f"\n=== Summary ===")
            print(f"Resources to upload: {len(tasks)}")
            print(f"Total files: {total_files}")
            print(f"Skipped: {len(skipped)}")

            return {"success": [], "failed": [], "skipped": skipped}

        # Execute uploads in parallel
        results: dict = {"success": [], "failed": [], "skipped": skipped}

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(process_upload, conn, task): task
                for task in tasks
            }

            for future in as_completed(futures):
                task = futures[future]
                try:
                    result = future.result()
                    entry = {
                        "bids": f"{task.bids_subject}/{task.bids_session}",
                        "xnat_session": task.xnat_session,
                        "resource": task.resource_label,
                        "uploaded": result.success_count,
                        "failed": result.fail_count,
                        "errors": result.errors,
                    }
                    if result.success:
                        results["success"].append(entry)
                        logger.info(
                            f"Uploaded {task.resource_label} for {task.xnat_session}: "
                            f"{result.success_count} files"
                        )
                    else:
                        results["failed"].append(entry)
                        logger.error(
                            f"Failed {task.resource_label} for {task.xnat_session}: "
                            f"{result.fail_count} failures"
                        )
                except Exception as e:
                    logger.error(f"Task raised exception: {e}")
                    results["failed"].append({
                        "bids": f"{task.bids_subject}/{task.bids_session}",
                        "xnat_session": task.xnat_session,
                        "resource": task.resource_label,
                        "uploaded": 0,
                        "failed": len(task.local_files),
                        "errors": [str(e)],
                    })

        total_uploaded = sum(e["uploaded"] for e in results["success"])
        total_failed = sum(e["failed"] for e in results["failed"])
        logger.info(
            f"Completed: {len(results['success'])} resources succeeded "
            f"({total_uploaded} files), {len(results['failed'])} failed "
            f"({total_failed} files)"
        )

        return results

    finally:
        logout(conn)
