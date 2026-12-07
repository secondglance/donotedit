"""Check staged changes or a commit range for generated-file edits."""

import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .changes import Change, committed_snapshot, patch_snapshots, snapshots
from .discovery import Artifact, scan
from .provenance import Confidence
from .repository import Repository, RepositoryView, ScanError, git, repository_root

ALLOW = "donotedit:allow"


@dataclass(frozen=True)
class Finding:
    change: Change
    artifact: Artifact
    detected_in: tuple[str, ...]

    @property
    def path(self) -> str:
        return self.change.after or self.artifact.path

    def as_json(self) -> dict:
        return {
            **asdict(self.artifact), "path": self.path, "change": self.change.kind,
            "previous_path": self.change.before if self.change.before != self.path else None,
            "detected_in": list(self.detected_in), "guidance": self.artifact.guidance(),
        }


@dataclass(frozen=True)
class CheckResult:
    mode: str
    findings: tuple[Finding, ...]
    override: str | None = None

    @property
    def status(self) -> str:
        if self.findings:
            return "allowed" if self.override else "blocked"
        return "pass"

    def as_json(self) -> dict:
        return {
            "schema_version": 1, "status": self.status, "mode": self.mode,
            "findings": [item.as_json() for item in self.findings],
            "override": {"kind": self.override, "value": ALLOW} if self.override else None,
        }


def check(
    directory: Path, revisions: str | None, message: Path | None, labels: list[str],
) -> CheckResult:
    if message is not None and revisions is not None:
        raise ScanError("A commit message override applies only to staged changes.")
    if labels and revisions is None:
        raise ScanError("Pull request labels apply only to a revision range.")
    root = repository_root(directory)
    override = "pr-label" if ALLOW in labels else None
    if message is not None:
        trailers = git(
            root, "-c", "trailer.separators=:", "interpret-trailers", "--parse",
            input_data=message.read_bytes(),
        )
        if re.search(rb"^donotedit:[ \t]*allow\r?$", trailers, re.MULTILINE):
            override = "commit-trailer"

    with snapshots(root, revisions) as (base, head, changes):
        findings = _findings(base, head, changes)
    return CheckResult("range" if revisions is not None else "staged", findings, override)


def check_patch(root: Path, diff: bytes) -> CheckResult:
    with patch_snapshots(root, diff) as (base, head, changes):
        return CheckResult("diff", _findings(base, head, changes))


def check_files(repo: Repository, paths: set[str]) -> CheckResult:
    with committed_snapshot(repo.root, allow_unborn=True) as base:
        tracked = set(base.files)
        present = set(repo.files)
        changes = [
            Change("M", path if path in tracked else None, path if path in present else None)
            for path in sorted(paths)
        ]
        return CheckResult("files", _findings(base, repo, changes))


def _findings(base: RepositoryView, head: RepositoryView, changes: list[Change]) -> tuple[Finding, ...]:
    before = {item.path: item for item in scan(base, {c.before for c in changes if c.before is not None})}
    after = {item.path: item for item in scan(head, {c.after for c in changes if c.after is not None})}
    return tuple(
        _finding(change, before.get(change.before), after.get(change.after))
        for change in changes
        if change.before in before or change.after in after
    )


def _finding(change: Change, before: Artifact | None, after: Artifact | None) -> Finding:
    sides = tuple(side for side, item in (("before", before), ("after", after)) if item is not None)
    preferred = after or before
    assert preferred is not None
    if before and after:
        if after.confidence == Confidence.UNKNOWN and before.confidence != Confidence.UNKNOWN:
            preferred = before
        preferred = replace(preferred, evidence=tuple(sorted(set(before.evidence) | set(after.evidence))))
    return Finding(change, preferred, sides)
