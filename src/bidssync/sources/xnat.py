"""XNAT pull logic — download BIDS data from XNAT and reconstruct directory structure."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import requests

from bidssync.bids import (
    XNATFileInfo,
    check_resource_on_disk,
    extract_bids_resource,
    extract_derivative_resource,
    preview_bids_structure,
)
from bidssync.nsessions import XNATConnection

logger = logging.getLogger(__name__)


def authenticate(host: str, username: str, password: str) -> XNATConnection:
    """Authenticate and obtain JSESSIONID token."""
    host = host.rstrip("/")

    resp = requests.post(
        f"{host}/data/JSESSION",
        auth=(username, password),
        timeout=30
    )
    try:
        resp.raise_for_status()
    except requests.HTTPError:
        body = resp.text[:500] if resp.text else "(empty)"
        logger.error(f"HTTP {resp.status_code} authenticating to {host}: {body}")
        raise
    jsessionid = resp.text.strip()

    logger.info(f"Authenticated to {host}")
    return XNATConnection(host=host, jsessionid=jsessionid)


def logout(conn: XNATConnection) -> None:
    """Invalidate JSESSIONID token."""
    try:
        session = conn.get_session()
        session.delete(f"{conn.host}/data/JSESSION", timeout=10)
        logger.info("Logged out from XNAT")
    except Exception as e:
        logger.warning(f"Logout failed: {e}")


def get_sessions(conn: XNATConnection, project: str) -> list[dict]:
    """Get all imaging sessions (experiments) in a project with subject info."""
    session = conn.get_session()
    resp = session.get(
        f"{conn.host}/data/projects/{project}/experiments",
        params={
            "format": "json",
            "xsiType": "xnat:imageSessionData",
            "columns": "ID,label,subject_ID,subject_label,xsiType"
        },
        timeout=60
    )
    resp.raise_for_status()
    return resp.json().get("ResultSet", {}).get("Result", [])


def get_subject_label(conn: XNATConnection, subject_id: str) -> str:
    """Get subject label from subject ID."""
    session = conn.get_session()
    resp = session.get(
        f"{conn.host}/data/subjects/{subject_id}",
        params={"format": "json"},
        timeout=30
    )
    resp.raise_for_status()
    data = resp.json()
    items = data.get("items", [])
    if items:
        return items[0].get("data_fields", {}).get("label", subject_id)
    return subject_id


def get_resources(conn: XNATConnection, experiment_id: str) -> list[dict]:
    """Get all resources for an experiment/session."""
    session = conn.get_session()
    resp = session.get(
        f"{conn.host}/data/experiments/{experiment_id}/resources",
        params={"format": "json"},
        timeout=30
    )
    resp.raise_for_status()
    return resp.json().get("ResultSet", {}).get("Result", [])


def list_resource_files(conn: XNATConnection, experiment_id: str, resource_label: str) -> list[XNATFileInfo]:
    """List files in a resource without downloading (returns paths and sizes)."""
    session = conn.get_session()
    resp = session.get(
        f"{conn.host}/data/experiments/{experiment_id}/resources/{resource_label}/files",
        params={"format": "json"},
        timeout=60
    )
    resp.raise_for_status()
    results = resp.json().get("ResultSet", {}).get("Result", [])
    files = []
    for r in results:
        uri = r.get("URI", "")
        size = int(r.get("Size", 0))
        # URI format: /data/experiments/.../resources/.../files/actual/path/file.nii
        # Extract everything after "/files/"
        if "/files/" in uri:
            path = uri.split("/files/", 1)[1]
        else:
            path = r.get("Name", "")
        files.append(XNATFileInfo(path=path, size=size))
    return files


def download_resource_zip(
    conn: XNATConnection,
    experiment_id: str,
    resource_label: str
) -> bytes:
    """Download a resource as a zip archive."""
    url = f"{conn.host}/data/experiments/{experiment_id}/resources/{resource_label}/files"
    logger.debug(f"Downloading {resource_label} from {url}")
    session = conn.get_session()
    start = time.monotonic()
    resp = session.get(
        url,
        params={"format": "zip"},
        stream=True,
        timeout=300  # 5 min timeout for large downloads
    )
    try:
        resp.raise_for_status()
    except requests.HTTPError:
        body = resp.text[:500] if resp.text else "(empty)"
        logger.error(f"HTTP {resp.status_code} downloading {resource_label}: {body}")
        raise

    chunks = []
    for chunk in resp.iter_content(chunk_size=8192):
        chunks.append(chunk)
    data = b"".join(chunks)
    elapsed = time.monotonic() - start
    logger.debug(
        f"Downloaded {resource_label} -> HTTP {resp.status_code}, "
        f"{len(data)} bytes in {elapsed:.1f}s"
    )
    return data


@dataclass
class DownloadTask:
    """A single resource download task."""
    experiment_id: str
    xnat_subject: str  # XNAT subject label (for logging)
    xnat_session: str  # XNAT session label (for logging)
    resource_label: str
    is_derivative: bool


@dataclass
class DownloadResult:
    """Result of a download task."""
    xnat_subject: str
    xnat_session: str
    resource: str
    success: bool
    message: str
    bids_subjects: set[str]
    bids_sessions: set[str]


def process_download(
    conn: XNATConnection,
    task: DownloadTask,
    output_dir: Path,
    bids_subjects_filter: set[str] | None = None,
    bids_sessions_filter: set[str] | None = None
) -> DownloadResult:
    """Process a single download task."""
    try:
        logger.debug(
            f"Downloading {task.resource_label} for "
            f"XNAT:{task.xnat_subject}/{task.xnat_session}"
        )

        zip_data = download_resource_zip(conn, task.experiment_id, task.resource_label)

        if task.is_derivative:
            result = extract_derivative_resource(
                zip_data, output_dir, task.resource_label,
                bids_subjects_filter, bids_sessions_filter
            )
        else:
            result = extract_bids_resource(
                zip_data, output_dir,
                bids_subjects_filter, bids_sessions_filter
            )

        bids_info = ", ".join(sorted(result.bids_subjects))
        if result.bids_sessions:
            bids_info += f" / {', '.join(sorted(result.bids_sessions))}"

        msg = f"{task.resource_label}: {result.file_count} files [{bids_info}]"
        logger.info(
            f"Extracted {task.resource_label} from "
            f"XNAT:{task.xnat_subject}/{task.xnat_session} -> "
            f"BIDS:{bids_info} ({result.file_count} files)"
        )

        return DownloadResult(
            xnat_subject=task.xnat_subject,
            xnat_session=task.xnat_session,
            resource=task.resource_label,
            success=True,
            message=msg,
            bids_subjects=result.bids_subjects,
            bids_sessions=result.bids_sessions
        )

    except Exception as e:
        logger.error(
            f"Failed {task.resource_label} for "
            f"XNAT:{task.xnat_subject}/{task.xnat_session}: {e}"
        )
        return DownloadResult(
            xnat_subject=task.xnat_subject,
            xnat_session=task.xnat_session,
            resource=task.resource_label,
            success=False,
            message=str(e),
            bids_subjects=set(),
            bids_sessions=set()
        )


def pull(
    host: str,
    project: str,
    output_dir: Path,
    username: str,
    password: str,
    bids_resource: str = "BIDS",
    derivatives: list[str] | None = None,
    xnat_subjects: list[str] | None = None,
    xnat_sessions: list[str] | None = None,
    bids_subjects: list[str] | None = None,
    bids_sessions: list[str] | None = None,
    max_workers: int = 4,
    dry_run: bool = False,
    delta: bool = False
) -> dict:
    """
    Download BIDS data from XNAT project.

    Args:
        host: XNAT host URL (e.g., https://xnat.example.org)
        project: XNAT project ID
        output_dir: Local BIDS directory root
        username: XNAT username
        password: XNAT password
        bids_resource: Name of BIDS resource (default: "BIDS")
        derivatives: List of derivative resource names to download
        xnat_subjects: Filter by XNAT subject labels (skip downloading others)
        xnat_sessions: Filter by XNAT session labels (skip downloading others)
        bids_subjects: Filter by BIDS subject IDs (e.g., sub-01) during extraction
        bids_sessions: Filter by BIDS session IDs (e.g., ses-01) during extraction
        max_workers: Number of parallel download threads
        dry_run: If True, only print what would be downloaded
        delta: If True, skip resources whose files already exist on disk

    Returns:
        Dict with 'success' and 'failed' lists.
    """
    if derivatives is None:
        derivatives = []

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    bids_subjects_filter = set(bids_subjects) if bids_subjects else None
    bids_sessions_filter = set(bids_sessions) if bids_sessions else None

    conn = authenticate(host, username, password)

    try:
        logger.info(f"Fetching sessions for project: {project}")
        xnat_session_list = get_sessions(conn, project)
        logger.info(f"Found {len(xnat_session_list)} XNAT sessions")

        tasks: list[DownloadTask] = []
        subject_label_cache: dict[str, str] = {}

        for xnat_sess in xnat_session_list:
            experiment_id = xnat_sess["ID"]
            session_label = xnat_sess.get("label", experiment_id)

            subject_label = xnat_sess.get("subject_label")
            if not subject_label:
                subject_id = xnat_sess.get("subject_ID")
                if subject_id:
                    if subject_id not in subject_label_cache:
                        try:
                            subject_label_cache[subject_id] = get_subject_label(conn, subject_id)
                        except Exception:
                            subject_label_cache[subject_id] = subject_id
                    subject_label = subject_label_cache[subject_id]
                else:
                    subject_label = "unknown"

            if xnat_subjects and subject_label not in xnat_subjects:
                continue
            if xnat_sessions and session_label not in xnat_sessions:
                continue

            logger.debug(f"Checking resources for XNAT:{subject_label}/{session_label}")
            resources = get_resources(conn, experiment_id)
            resource_labels = {r["label"] for r in resources}

            if bids_resource in resource_labels:
                tasks.append(DownloadTask(
                    experiment_id=experiment_id,
                    xnat_subject=subject_label,
                    xnat_session=session_label,
                    resource_label=bids_resource,
                    is_derivative=False
                ))
            else:
                logger.warning(
                    f"No {bids_resource} resource for XNAT:{subject_label}/{session_label}"
                )

            for deriv in derivatives:
                if deriv in resource_labels:
                    tasks.append(DownloadTask(
                        experiment_id=experiment_id,
                        xnat_subject=subject_label,
                        xnat_session=session_label,
                        resource_label=deriv,
                        is_derivative=True
                    ))
                else:
                    logger.warning(
                        f"No {deriv} resource for XNAT:{subject_label}/{session_label}"
                    )

        logger.info(f"Queued {len(tasks)} download tasks")

        # Delta mode: filter out resources already present on disk
        skipped_tasks: list[tuple[DownloadTask, int, int]] = []
        if delta and tasks:
            logger.info("Delta mode: checking existing files on disk...")
            original_count = len(tasks)
            filtered_tasks = []
            for task in tasks:
                xnat_files = list_resource_files(conn, task.experiment_id, task.resource_label)
                all_present, present, total = check_resource_on_disk(
                    xnat_files, output_dir, task.is_derivative, task.resource_label
                )
                if all_present:
                    logger.info(
                        f"Skipping {task.resource_label} for "
                        f"XNAT:{task.xnat_subject}/{task.xnat_session} "
                        f"({present}/{total} files already on disk)"
                    )
                    skipped_tasks.append((task, present, total))
                else:
                    logger.info(
                        f"Need {task.resource_label} for "
                        f"XNAT:{task.xnat_subject}/{task.xnat_session} "
                        f"({present}/{total} files on disk, {total - present} missing)"
                    )
                    filtered_tasks.append(task)
            tasks = filtered_tasks
            logger.info(f"Delta: {original_count - len(tasks)} skipped, {len(tasks)} to download")

        if bids_subjects_filter:
            logger.info(f"BIDS subject filter: {sorted(bids_subjects_filter)}")
        if bids_sessions_filter:
            logger.info(f"BIDS session filter: {sorted(bids_sessions_filter)}")

        if dry_run:
            print("\n=== DRY RUN: Previewing BIDS structure ===\n")

            all_bids_subjects: set[str] = set()
            all_bids_sessions: set[str] = set()

            if skipped_tasks:
                print(f"--- Already on disk ({len(skipped_tasks)} resources) ---\n")
                for task, present, total in skipped_tasks:
                    print(
                        f"  [SKIP] {task.xnat_subject}/{task.xnat_session} "
                        f"[{task.resource_label}] ({present}/{total} files)"
                    )
                print()

            if tasks:
                header = f"--- To download ({len(tasks)} resources) ---"
                if delta:
                    header = f"--- Missing/changed ({len(tasks)} resources) ---"
                print(f"{header}\n")
            elif delta:
                print("Everything is up to date!\n")

            for task in tasks:
                print(f"XNAT Source: {task.xnat_subject}/{task.xnat_session} [{task.resource_label}]")

                try:
                    xnat_files = list_resource_files(conn, task.experiment_id, task.resource_label)
                    file_paths = [f.path for f in xnat_files]
                    subjects, sessions, modalities, top_folders = preview_bids_structure(
                        file_paths,
                        is_derivative=task.is_derivative,
                        resource_label=task.resource_label
                    )

                    all_bids_subjects.update(subjects)
                    all_bids_sessions.update(sessions)

                    if task.is_derivative:
                        dest_prefix = f"derivatives/{task.resource_label.lower()}/"
                        non_sub_folders = sorted(f for f in top_folders if not f.startswith("sub-"))
                        if non_sub_folders:
                            print(f"  Includes: {', '.join(non_sub_folders)}/")
                    else:
                        dest_prefix = ""

                    for subj in sorted(subjects):
                        subj_sessions = [s for s in sessions if any(
                            f"{subj}/{s}" in key for key in modalities.keys()
                        )]
                        if subj_sessions:
                            for sess in sorted(subj_sessions):
                                key = f"{subj}/{sess}"
                                mods = sorted(modalities.get(key, set()))
                                mod_str = ", ".join(mods) if mods else "?"
                                print(f"  -> {dest_prefix}{subj}/{sess}/ ({mod_str})")
                        else:
                            mods = sorted(modalities.get(subj, set()))
                            mod_str = ", ".join(mods) if mods else "?"
                            print(f"  -> {dest_prefix}{subj}/ ({mod_str})")

                except Exception as e:
                    print(f"  [Error previewing: {e}]")

                print()

            print("=== Summary ===")
            if delta:
                print(f"Already on disk: {len(skipped_tasks)} resources")
                print(f"To download: {len(tasks)} resources")
            if all_bids_subjects:
                print(f"BIDS Subjects to download: {sorted(all_bids_subjects)}")
            if all_bids_sessions:
                print(f"BIDS Sessions to download: {sorted(all_bids_sessions)}")
            if not delta:
                print(f"Total resources to download: {len(tasks)}")

            return {"success": [], "failed": [], "bids_subjects": all_bids_subjects, "bids_sessions": all_bids_sessions}

        # Execute downloads in parallel
        results: dict = {"success": [], "failed": [], "bids_subjects": set(), "bids_sessions": set()}

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(
                    process_download, conn, task, output_dir,
                    bids_subjects_filter, bids_sessions_filter
                ): task
                for task in tasks
            }

            for future in as_completed(futures):
                task = futures[future]
                try:
                    result = future.result()
                    result_entry = {
                        "xnat_subject": result.xnat_subject,
                        "xnat_session": result.xnat_session,
                        "resource": result.resource,
                        "message": result.message,
                        "bids_subjects": result.bids_subjects,
                        "bids_sessions": result.bids_sessions
                    }
                    if result.success:
                        results["success"].append(result_entry)
                        results["bids_subjects"].update(result.bids_subjects)
                        results["bids_sessions"].update(result.bids_sessions)
                    else:
                        results["failed"].append(result_entry)
                except Exception as e:
                    logger.error(f"Task raised exception: {e}")
                    results["failed"].append({
                        "xnat_subject": task.xnat_subject,
                        "xnat_session": task.xnat_session,
                        "resource": task.resource_label,
                        "message": str(e),
                        "bids_subjects": set(),
                        "bids_sessions": set()
                    })

        logger.info(
            f"Completed: {len(results['success'])} succeeded, "
            f"{len(results['failed'])} failed"
        )
        logger.info(f"BIDS subjects extracted: {sorted(results['bids_subjects'])}")
        if results["bids_sessions"]:
            logger.info(f"BIDS sessions extracted: {sorted(results['bids_sessions'])}")

        return results

    finally:
        logout(conn)
