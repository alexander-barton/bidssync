"""Unified CLI entry point for bidssync."""

import argparse
import logging
from pathlib import Path

from bidssync.auth import get_credential
from bidssync.config import (
    get_destination_config,
    get_mapping_config,
    get_redcap_to_bids_config,
    get_source_config,
    load_config,
)


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    """Add arguments shared across subcommands."""
    parser.add_argument(
        "--config", type=Path,
        help="Path to bidssync.yaml config file"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would happen without doing it"
    )
    parser.add_argument(
        "-v", "--verbose", action="count", default=0,
        help="Increase logging verbosity (-v INFO, -vv DEBUG, -vvv DEBUG+thread/module)"
    )
    parser.add_argument(
        "--log-file", type=Path,
        help="Write logs to file"
    )


def _add_xnat_pull_args(parser: argparse.ArgumentParser) -> None:
    """Add arguments for 'pull xnat' subcommand."""
    parser.add_argument("--host", help="XNAT host URL")
    parser.add_argument("--project", help="XNAT project ID")
    parser.add_argument("--output", type=Path, help="Output BIDS directory")
    parser.add_argument("-u", "--username", help="XNAT username")
    parser.add_argument("-p", "--password", help="XNAT password")
    parser.add_argument(
        "--bids-resource", default=None,
        help="Name of BIDS resource (default: BIDS)"
    )
    parser.add_argument(
        "--derivatives", nargs="+", default=None,
        help="Derivative resources to download (e.g., FMRIPREP QSIPREP)"
    )
    parser.add_argument(
        "--xnat-subjects", nargs="+",
        help="Only download from these XNAT subject labels"
    )
    parser.add_argument(
        "--xnat-sessions", nargs="+",
        help="Only download from these XNAT session labels"
    )
    parser.add_argument(
        "--bids-subjects", nargs="+",
        help="Only extract these BIDS subjects (e.g., sub-01 sub-02)"
    )
    parser.add_argument(
        "--bids-sessions", nargs="+",
        help="Only extract these BIDS sessions (e.g., ses-01 ses-02)"
    )
    parser.add_argument(
        "--workers", type=int, default=None,
        help="Number of parallel download threads (default: 4)"
    )
    parser.add_argument(
        "--delta", action="store_true",
        help="Only download resources with missing or size-mismatched files on disk"
    )


def _add_xnat_push_args(parser: argparse.ArgumentParser) -> None:
    """Add arguments for 'push xnat' subcommand."""
    parser.add_argument("--host", help="XNAT host URL")
    parser.add_argument("--project", help="XNAT project ID")
    parser.add_argument("--bids-dir", type=Path, help="Local BIDS directory root")
    parser.add_argument("-u", "--username", help="XNAT username")
    parser.add_argument("-p", "--password", help="XNAT password")
    parser.add_argument(
        "--derivatives", nargs="+", default=None,
        help="Derivative names to upload (e.g., FMRIPREP QSIPREP)"
    )
    parser.add_argument(
        "--no-bids", action="store_true",
        help="Skip uploading raw BIDS (derivatives only)"
    )
    parser.add_argument(
        "--mapping", help="CSV mapping file"
    )
    parser.add_argument(
        "--pad-width", type=int, default=None,
        help="Zero-pad width for subject number (default: 8)"
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="Overwrite existing resources/files on XNAT"
    )
    parser.add_argument(
        "--delta", action="store_true",
        help="Per-file upload: skip unchanged files, warn on size changes (add --overwrite to upload changed files)"
    )
    parser.add_argument(
        "--bids-subjects", nargs="+",
        help="Only upload these BIDS subjects"
    )
    parser.add_argument(
        "--bids-sessions", nargs="+",
        help="Only upload these BIDS sessions"
    )
    parser.add_argument(
        "--workers", type=int, default=None,
        help="Number of parallel upload threads (default: 4)"
    )


def _add_redcap_pull_args(parser: argparse.ArgumentParser) -> None:
    """Add arguments for 'pull redcap' subcommand."""
    parser.add_argument("--url", help="REDCap API URL")
    parser.add_argument("--token", help="REDCap API token")
    parser.add_argument("--output", type=Path, help="Output BIDS directory")
    parser.add_argument(
        "--id-field", default=None,
        help="REDCap field containing subject ID (default: record_id)"
    )
    parser.add_argument(
        "--session-field", default=None,
        help="REDCap field/event for session mapping"
    )
    parser.add_argument(
        "--delta", action="store_true",
        help="Only write files whose content has changed"
    )


def _setup_logging(verbose: int, log_file: Path | None) -> None:
    """Configure logging.

    Args:
        verbose: Verbosity level.
            0 = WARNING (errors and warnings only)
            1 = INFO (progress summaries, resource-level results)
            2 = DEBUG (per-file detail, delta comparisons, HTTP status codes)
            3+ = DEBUG with module name and thread name in format
        log_file: Optional path to write logs.
    """
    if verbose >= 2:
        log_level = logging.DEBUG
    elif verbose == 1:
        log_level = logging.INFO
    else:
        log_level = logging.WARNING

    if verbose >= 3:
        log_format = "%(asctime)s [%(levelname)s] %(name)s (%(threadName)s) %(message)s"
    else:
        log_format = "%(asctime)s [%(levelname)s] %(message)s"

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(
        level=log_level, format=log_format, handlers=handlers, force=True
    )


def _handle_pull_xnat(args: argparse.Namespace) -> None:
    """Handle 'pull xnat' subcommand."""
    from bidssync.sources.xnat import pull

    config = {}
    xnat_config: dict = {}
    if args.config:
        config = load_config(args.config)
        xnat_config = get_source_config(config, "xnat")

    host = args.host or xnat_config.get("host")
    project = args.project or xnat_config.get("project")
    output_dir = args.output or Path(config.get("bids_dir", "."))
    bids_resource = args.bids_resource or xnat_config.get("bids_resource", "BIDS")
    derivatives = args.derivatives or xnat_config.get("derivatives", [])
    workers = args.workers or 4

    if not host:
        raise SystemExit("Error: --host is required (or set in config)")
    if not project:
        raise SystemExit("Error: --project is required (or set in config)")

    username = args.username or get_credential("xnat", "username", "XNAT username")
    password = args.password or get_credential("xnat", "password", "XNAT password")

    results = pull(
        host=host,
        project=project,
        output_dir=output_dir,
        username=username,
        password=password,
        bids_resource=bids_resource,
        derivatives=derivatives,
        xnat_subjects=args.xnat_subjects,
        xnat_sessions=args.xnat_sessions,
        bids_subjects=args.bids_subjects,
        bids_sessions=args.bids_sessions,
        max_workers=workers,
        dry_run=args.dry_run,
        delta=args.delta,
    )

    if results.get("failed"):
        print("\n--- FAILED DOWNLOADS ---")
        for f in results["failed"]:
            print(f"  XNAT:{f['xnat_subject']}/{f['xnat_session']} - {f['resource']}: {f['message']}")


def _handle_push_xnat(args: argparse.Namespace) -> None:
    """Handle 'push xnat' subcommand."""
    from bidssync.destinations.xnat import push

    config = {}
    xnat_config: dict = {}
    mapping_config: dict = {}
    if args.config:
        config = load_config(args.config)
        xnat_config = get_destination_config(config, "xnat")
        mapping_config = get_mapping_config(config)

    host = args.host or xnat_config.get("host")
    project = args.project or xnat_config.get("project")
    bids_dir = args.bids_dir or Path(config.get("bids_dir", "."))
    pad_width = args.pad_width or xnat_config.get("pad_width", 8)
    mapping_file = args.mapping or mapping_config.get("file")
    workers = args.workers or 4

    if not host:
        raise SystemExit("Error: --host is required (or set in config)")
    if not project:
        raise SystemExit("Error: --project is required (or set in config)")

    username = args.username or get_credential("xnat", "username", "XNAT username")
    password = args.password or get_credential("xnat", "password", "XNAT password")

    results = push(
        host=host,
        project=project,
        bids_dir=bids_dir,
        username=username,
        password=password,
        derivatives=args.derivatives or [],
        no_bids=args.no_bids,
        mapping_file=mapping_file,
        pad_width=pad_width,
        overwrite=args.overwrite,
        delta=args.delta,
        bids_subjects=args.bids_subjects,
        bids_sessions=args.bids_sessions,
        max_workers=workers,
        dry_run=args.dry_run,
    )

    if results.get("failed"):
        print("\n--- FAILED UPLOADS ---")
        for f in results["failed"]:
            print(
                f"  {f['bids']} -> XNAT:{f['xnat_session']} [{f['resource']}]: "
                f"{f['failed']} failures"
            )
            for err in f.get("errors", [])[:5]:
                print(f"    {err}")


def _handle_pull_redcap(args: argparse.Namespace) -> None:
    """Handle 'pull redcap' subcommand."""
    from bidssync.sources.redcap import pull

    config = {}
    redcap_config: dict = {}
    mapping_config: dict = {}
    redcap_to_bids: dict = {}
    if args.config:
        config = load_config(args.config)
        redcap_config = get_source_config(config, "redcap")
        mapping_config = get_mapping_config(config)
        redcap_to_bids = get_redcap_to_bids_config(config)

    url = args.url or redcap_config.get("url")
    output_dir = args.output or Path(config.get("bids_dir", "."))
    id_field = args.id_field or mapping_config.get("id_field", "record_id")
    session_field = args.session_field or mapping_config.get("session_field")

    if not url:
        raise SystemExit("Error: --url is required (or set in config)")

    token = args.token or get_credential("redcap", "token", "REDCap API token")

    participants_mapping = redcap_to_bids.get("participants", {})
    phenotype_mapping = redcap_to_bids.get("phenotype", {})

    pull(
        url=url,
        token=token,
        output_dir=output_dir,
        id_field=id_field,
        session_field=session_field,
        participants_mapping=participants_mapping,
        phenotype_mapping=phenotype_mapping,
        dry_run=args.dry_run,
        delta=args.delta,
    )


def main() -> None:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="bidssync",
        description="Sync BIDS neuroimaging data with XNAT, REDCap, and other sources",
    )
    subparsers = parser.add_subparsers(dest="command", help="Command")

    # pull subcommand
    pull_parser = subparsers.add_parser("pull", help="Pull data from a source")
    pull_subparsers = pull_parser.add_subparsers(dest="source", help="Data source")

    # pull xnat
    pull_xnat_parser = pull_subparsers.add_parser("xnat", help="Pull from XNAT")
    _add_common_args(pull_xnat_parser)
    _add_xnat_pull_args(pull_xnat_parser)

    # pull redcap
    pull_redcap_parser = pull_subparsers.add_parser("redcap", help="Pull from REDCap")
    _add_common_args(pull_redcap_parser)
    _add_redcap_pull_args(pull_redcap_parser)

    # push subcommand
    push_parser = subparsers.add_parser("push", help="Push data to a destination")
    push_subparsers = push_parser.add_subparsers(dest="destination", help="Data destination")

    # push xnat
    push_xnat_parser = push_subparsers.add_parser("xnat", help="Push to XNAT")
    _add_common_args(push_xnat_parser)
    _add_xnat_push_args(push_xnat_parser)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        raise SystemExit(1)

    _setup_logging(
        verbose=getattr(args, "verbose", 0),
        log_file=getattr(args, "log_file", None),
    )

    if args.command == "pull":
        if not getattr(args, "source", None):
            pull_parser.print_help()
            raise SystemExit(1)
        if args.source == "xnat":
            _handle_pull_xnat(args)
        elif args.source == "redcap":
            _handle_pull_redcap(args)
    elif args.command == "push":
        if not getattr(args, "destination", None):
            push_parser.print_help()
            raise SystemExit(1)
        if args.destination == "xnat":
            _handle_push_xnat(args)
