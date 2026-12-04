"""Command-line entry point for DoNotEdit."""

import argparse
import json
from pathlib import Path

from .discovery import scan
from .repository import Repository, ScanError


def _cell(value: str) -> str:
    if not value.isprintable() or "|" in value:
        return json.dumps(value, ensure_ascii=True)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="donotedit",
        description="Guard generated files against hand edits.",
    )
    commands = parser.add_subparsers(dest="command")
    scan_parser = commands.add_parser("scan", help="List generated artifacts and their evidence.")
    scan_parser.add_argument("path", nargs="?", type=Path, default=Path.cwd(), help="Path inside a Git worktree.")
    scan_parser.add_argument(
        "--explain", action="store_true", help="Show source confidence and how to regenerate each artifact."
    )
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return

    try:
        artifacts = scan(Repository.open(args.path))
    except (OSError, ScanError) as error:
        scan_parser.exit(2, f"donotedit scan: {error}\n")

    headings = "Artifact | Evidence | Generator | Source inputs"
    print(headings + " | Confidence | Guidance" if args.explain else headings)
    for artifact in artifacts:
        values = (
            artifact.path,
            ", ".join(artifact.evidence),
            artifact.generator or "-",
            ", ".join(artifact.sources) or "-",
        )
        if args.explain:
            values += (artifact.confidence.value, artifact.guidance())
        print(" | ".join(map(_cell, values)))
