"""The local MCP adapter for the existing discovery and guard engines."""

import json
import os
from pathlib import Path, PurePosixPath
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from .check import CheckResult, check_files, check_patch
from .discovery import Artifact, scan
from .repository import Repository, ScanError, repository_root

_PAGE_SIZE = 5
_MAX_DIFF_BYTES = 1024 * 1024
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
Offset = Annotated[int, Field(ge=0)]
RepositoryPath = Annotated[str, Field(min_length=1, max_length=4096)]


def _reply(data: dict, *, error: bool = False) -> CallToolResult:
    text = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return CallToolResult(
        content=[TextContent(type="text", text=text)], structuredContent=data, isError=error,
    )


def _error(message: str) -> CallToolResult:
    return _reply({"status": "error", "message": _short(message)}, error=True)


def _short(value: str, maximum: int = 240) -> str:
    return value if len(value) <= maximum else value[:maximum - 3] + "..."


def _repo_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.parts or path.is_absolute() or path.as_posix() != value or "\\" in value or "\0" in value
        or any(part == ".." or part.lower() == ".git" for part in path.parts)
        or (len(value) >= 2 and value[1] == ":")
    ):
        raise ValueError("Use paths relative to the repository root with forward slashes.")
    return value


def _next_offset(offset: int, count: int) -> int | None:
    return offset + _PAGE_SIZE if offset + _PAGE_SIZE < count else None


def _summary(artifact: Artifact) -> dict:
    return {
        "path": _short(artifact.path),
        "generator": _short(artifact.generator, 80) if artifact.generator else None,
        "confidence": artifact.confidence.value,
    }


def _check_reply(result: CheckResult, offset: int) -> CallToolResult:
    count = len(result.findings)
    top = result.findings[offset:offset + _PAGE_SIZE]
    return _reply({
        "status": result.status,
        "mode": result.mode,
        "finding_count": count,
        "findings": [
            {**_summary(item.artifact), "path": _short(item.path), "detected_in": list(item.detected_in)}
            for item in top
        ],
        "next_offset": _next_offset(offset, count),
    })


def build_server(root: Path) -> FastMCP:
    server = FastMCP(
        "donotedit",
        instructions="Check files before editing generated output. Use explain for source and regeneration details.",
    )

    @server.tool(name="scan", annotations=_READ_ONLY, structured_output=False)
    def scan_tool(offset: Offset = 0) -> CallToolResult:
        """Count generated artifacts and list up to five findings. Pass next_offset for another page."""
        try:
            repo = Repository.open(root)
            artifacts = scan(repo)
        except (OSError, ScanError) as error:
            return _error(str(error))
        return _reply({
            "file_count": len(repo.files),
            "artifact_count": len(artifacts),
            "findings": [_summary(item) for item in artifacts[offset:offset + _PAGE_SIZE]],
            "next_offset": _next_offset(offset, len(artifacts)),
        })

    @server.tool(name="check", annotations=_READ_ONLY, structured_output=False)
    def check_tool(
        paths: Annotated[list[RepositoryPath], Field(max_length=500)] | None = None,
        diff: str | None = None,
        offset: Offset = 0,
    ) -> CallToolResult:
        """Check a file list or a unified Git diff against HEAD. Supply exactly one of paths or diff."""
        try:
            if (paths is None) == (diff is None):
                raise ValueError("Provide exactly one of paths or diff.")
            if paths is not None:
                names = {_repo_path(path) for path in paths}
                result = check_files(Repository.open(root), names)
            else:
                assert diff is not None
                if len(diff) > _MAX_DIFF_BYTES:
                    raise ValueError("Git diffs must be at most 1 MiB.")
                patch = diff.encode("utf-8")
                if len(patch) > _MAX_DIFF_BYTES:
                    raise ValueError("Git diffs must be at most 1 MiB.")
                result = check_patch(root, patch) if patch.strip() else CheckResult("diff", ())
        except (OSError, ScanError, ValueError) as error:
            return _error(str(error))
        return _check_reply(result, offset)

    @server.tool(name="explain", annotations=_READ_ONLY, structured_output=False)
    def explain_tool(path: RepositoryPath, source_offset: Offset = 0) -> CallToolResult:
        """Explain whether a file is generated and show its sources and regeneration command when known."""
        try:
            name = _repo_path(path)
            repo = Repository.open(root)
            artifacts = scan(repo, {name})
        except (OSError, ScanError, ValueError) as error:
            return _error(str(error))
        if not artifacts:
            return _reply({
                "path": _short(name), "in_inventory": name in repo.files, "generated": False,
            })

        artifact = artifacts[0]
        command = artifact.regeneration.display() if artifact.regeneration else None
        return _reply({
            **_summary(artifact),
            "generated": True,
            "evidence": [_short(item, 100) for item in artifact.evidence[:_PAGE_SIZE]],
            "source_count": len(artifact.sources),
            "sources": [_short(item) for item in artifact.sources[source_offset:source_offset + _PAGE_SIZE]],
            "next_source_offset": _next_offset(source_offset, len(artifact.sources)),
            "regeneration_command": _short(command, 512) if command else None,
            "command_truncated": bool(command and len(command) > 512),
        })

    return server


def serve(directory: Path) -> None:
    os.environ["GIT_NO_LAZY_FETCH"] = "1"
    build_server(repository_root(directory)).run(transport="stdio")
