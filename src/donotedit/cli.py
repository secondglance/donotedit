"""Command-line entry point for DoNotEdit."""

import argparse
import json
from pathlib import Path

from .check import ALLOW, check
from .discovery import scan
from .repository import Repository, ScanError
from .verify import verify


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
    check_parser = commands.add_parser("check", help="Block generated-file changes in Git.")
    check_parser.add_argument("revisions", nargs="?", help="BASE..HEAD or BASE...HEAD. Defaults to staged changes.")
    check_parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Path inside a Git worktree.")
    check_parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    check_parser.add_argument("--commit-message", type=Path, help="Commit message file supplied by the commit-msg hook.")
    check_parser.add_argument("--pr-label", action="append", default=[], help="Pull request label. May be repeated.")
    verify_parser = commands.add_parser("verify", help="Compare committed artifacts with sandboxed regeneration.")
    verify_parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Path inside a Git worktree.")
    verify_parser.add_argument("--image", help="Trusted local Linux Docker image with the generator and its tools.")
    serve_parser = commands.add_parser("serve", help="Serve read-only DoNotEdit tools over MCP stdio.")
    serve_parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Path inside a Git worktree.")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    if args.command == "serve":
        try:
            from .mcp_server import serve
        except ModuleNotFoundError as error:
            if error.name != "mcp":
                raise
            serve_parser.exit(2, 'donotedit serve: install the MCP extra with pip install "donotedit[mcp]".\n')
        try:
            serve(args.repo)
        except (OSError, ScanError) as error:
            serve_parser.exit(2, f"donotedit serve: {error}\n")
        return
    if args.command == "check":
        try:
            result = check(args.repo, args.revisions, args.commit_message, args.pr_label)
        except (OSError, ScanError) as error:
            if args.json:
                print(json.dumps({"schema_version": 1, "status": "error", "error": str(error)}))
            else:
                check_parser.exit(2, f"donotedit check: {error}\n")
            raise SystemExit(2)
        if args.json:
            print(json.dumps(result.as_json()))
        else:
            print(f"DoNotEdit {result.status}. Generated files changed: {len(result.findings)}.")
            if result.override:
                print(f"Override used ({result.override}): {ALLOW}")
            for finding in result.findings:
                print(f"{_cell(finding.path)}: {_cell(finding.artifact.guidance())}")
        raise SystemExit(1 if result.status == "blocked" else 0)

    if args.command == "verify":
        try:
            freshness = verify(args.repo, args.image)
        except (OSError, ScanError) as error:
            verify_parser.exit(2, f"donotedit verify: {error}\n")
        for item in freshness:
            detail = f" | {_cell(item.reason)}" if item.reason else ""
            print(f"{item.status} | {_cell(item.path)}{detail}")
        counts = {status: sum(item.status == status for item in freshness) for status in ("current", "stale", "skipped")}
        print(f"DoNotEdit verify: {counts['current']} current, {counts['stale']} stale, {counts['skipped']} skipped.")
        raise SystemExit(1 if counts["stale"] else 0)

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
