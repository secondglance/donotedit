"""Compare Git snapshots and read just the blobs discovery needs."""

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .repository import ScanError, generated_attributes, git, git_environment

_REGULAR = {b"100644", b"100755"}
_RANGE = re.compile(r"([^\s]+?)(\.\.\.?)([^\s.][^\s]*)")
_DIFF_ARGS = ("diff", "--no-ext-diff", "--name-status", "-z", "--find-renames")


@dataclass(frozen=True)
class Change:
    kind: str
    before: str | None
    after: str | None


def _changes(data: bytes) -> list[Change]:
    fields = iter(data[:-1].split(b"\0")) if data else iter(())
    changes = []
    for status in fields:
        kind = chr(status[0])
        path = os.fsdecode(next(fields))
        if kind in "RC":
            changes.append(Change(kind, path, os.fsdecode(next(fields))))
        elif kind in "AMDT":
            changes.append(Change(kind, None if kind == "A" else path, None if kind == "D" else path))
        else:
            raise ScanError(f"Cannot check a Git change with status {kind}. Resolve any unmerged files first.")
    return changes


class BlobReader:
    def __init__(self, process: subprocess.Popen):
        self.process = process

    def read(self, oid: bytes, limit: int | None) -> bytes:
        source, target = self.process.stdout, self.process.stdin
        assert source is not None and target is not None
        target.write(oid + b"\n")
        target.flush()
        header = source.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ScanError("Git could not read a required file blob.")
        size = int(header[2])
        count = size if limit is None else min(size, limit)
        content = source.read(count)
        remaining = size - count
        while remaining:
            chunk = source.read(min(remaining, 65536))
            if not chunk:
                raise ScanError("Git ended a file blob before all data was read.")
            remaining -= len(chunk)
        if len(content) != count or source.read(1) != b"\n":
            raise ScanError("Git returned an incomplete file blob.")
        return content


class Snapshot:
    def __init__(
        self, root: Path, reader: BlobReader, revision: str | None = None, index: Path | None = None,
        objects: Path | None = None,
    ):
        self.root, self.reader, self.revision, self.index = root, reader, revision, index
        self.objects = objects
        self.entries = {}
        if index is not None:
            records = git(root, "ls-files", "--stage", "-z", index=index, objects=objects)
        elif revision is not None:
            records = git(root, "ls-tree", "-r", "-z", revision, objects=objects)
        else:
            records = b""
        for record in records.split(b"\0"):
            if not record:
                continue
            info, name = record.split(b"\t", 1)
            mode, middle, last = info.split()
            if index is None or last == b"0":
                self.entries[os.fsdecode(name)] = (mode, middle if index is not None else last)
        self.files = tuple(name for name, (mode, _) in self.entries.items() if mode in _REGULAR)

    def read_config(self, name: str) -> bytes | None:
        if name not in self.entries:
            return None
        if self.entries[name][0] not in _REGULAR:
            raise ValueError("expected a regular file in the repository root")
        return self.read_bytes(name)

    def read_bytes(self, name: str, limit: int | None = None) -> bytes:
        entry = self.entries.get(name)
        if entry is None or entry[0] not in _REGULAR:
            raise FileNotFoundError(name)
        return self.reader.read(entry[1], limit)

    def generated_attributes(self, paths: tuple[str, ...]) -> set[str]:
        args = ("--cached",) if self.index is not None else ("--source", self.revision)
        return generated_attributes(self.root, paths, *args, index=self.index, objects=self.objects) if paths else set()


def _revision(root: Path, ref: str) -> str:
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode("ascii").strip()


@contextmanager
def _index_copy(root: Path) -> Iterator[Path]:
    original = Path(os.fsdecode(git(root, "rev-parse", "--git-path", "index")).rstrip("\r\n"))
    if not original.is_absolute():
        original = root / original
    with TemporaryDirectory(prefix="donotedit-") as directory:
        index = Path(directory) / "index"
        if original.exists():
            shutil.copyfile(original, index)
        yield index


@contextmanager
def _blob_reader(root: Path, objects: Path | None = None) -> Iterator[BlobReader]:
    with subprocess.Popen(
        ["git", "-C", str(root), "cat-file", "--batch"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=git_environment(objects=objects),
    ) as process:
        try:
            yield BlobReader(process)
        except BaseException:
            if process.poll() is None:
                process.terminate()
            raise


@contextmanager
def committed_snapshot(root: Path, *, allow_unborn: bool = False) -> Iterator[Snapshot]:
    revision = _head(root) if allow_unborn else _revision(root, "HEAD")
    with _blob_reader(root) as reader:
        yield Snapshot(root, reader, revision)


def _head(root: Path) -> str | None:
    try:
        return _revision(root, "HEAD")
    except ScanError:
        return None


@contextmanager
def patch_snapshots(root: Path, patch: bytes) -> Iterator[tuple[Snapshot, Snapshot, list[Change]]]:
    """Apply a proposed Git patch to a temporary index and object database."""
    before = _head(root)
    original = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects").rstrip(b"\r\n")
    if not original or b"\n" in original or b"\r" in original:
        raise ScanError("The Git object directory cannot be used for a temporary patch check.")
    with TemporaryDirectory(prefix="donotedit-patch-") as directory:
        index = Path(directory) / "index"
        objects = Path(directory) / "objects"
        (objects / "info").mkdir(parents=True)
        (objects / "info" / "alternates").write_bytes(original + b"\n")

        options = {"index": index, "objects": objects}
        git(root, "-c", "core.fsmonitor=false", "read-tree", before or "--empty", **options)
        try:
            git(
                root, "-c", "core.fsmonitor=false", "apply", "--cached", "--whitespace=nowarn", "-",
                input_data=patch, **options,
            )
        except ScanError as error:
            raise ScanError("The Git diff could not be applied to committed HEAD.") from error
        diff_ref = (before,) if before else ()
        changes = _changes(git(root, *_DIFF_ARGS, "--cached", *diff_ref, "--", **options))
        with _blob_reader(root, objects) as reader:
            yield Snapshot(root, reader, before, objects=objects), Snapshot(root, reader, **options), changes


@contextmanager
def snapshots(root: Path, revisions: str | None) -> Iterator[tuple[Snapshot, Snapshot, list[Change]]]:
    with _blob_reader(root) as reader:
        if revisions is None:
            before = _head(root)
            with _index_copy(root) as index:
                diff_ref = () if before is None else (before,)
                changes = _changes(git(root, *_DIFF_ARGS, "--cached", *diff_ref, "--", index=index))
                if changes:
                    yield Snapshot(root, reader, before), Snapshot(root, reader, index=index), changes
                else:
                    empty = Snapshot(root, reader)
                    yield empty, empty, changes
        else:
            match = _RANGE.fullmatch(revisions)
            if not match:
                raise ScanError("Use BASE..HEAD or BASE...HEAD for a revision range.")
            before, after = _revision(root, match[1]), _revision(root, match[3])
            if match[2] == "...":
                try:
                    before = git(root, "merge-base", before, after).decode("ascii").strip()
                except ScanError as error:
                    raise ScanError("No merge base found. Fetch both branches with enough history.") from error
            changes = _changes(git(root, *_DIFF_ARGS, before, after, "--"))
            if changes:
                yield Snapshot(root, reader, before), Snapshot(root, reader, after), changes
            else:
                empty = Snapshot(root, reader)
                yield empty, empty, changes
