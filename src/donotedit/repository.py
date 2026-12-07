"""Read working-tree files and attributes using Git's path semantics."""

import os
import stat
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Protocol


class ScanError(Exception):
    """The scan cannot proceed."""


def git_environment(index: Path | None = None, objects: Path | None = None) -> dict[str, str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_ATTR_NOSYSTEM": "1"}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    if objects is not None:
        env["GIT_OBJECT_DIRECTORY"] = str(objects)
        env.pop("GIT_ALTERNATE_OBJECT_DIRECTORIES", None)
    return env


def git(
    directory: Path, *args: str, input_data: bytes | None = None,
    index: Path | None = None, objects: Path | None = None,
) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            input=input_data,
            stdin=subprocess.DEVNULL if input_data is None else None,
            capture_output=True,
            check=True,
            env=git_environment(index, objects),
        )
    except FileNotFoundError as error:
        raise ScanError("Git is required to scan a repository.") from error
    except subprocess.CalledProcessError as error:
        raise ScanError(os.fsdecode(error.stderr).strip() or f"git {args[0]} failed.") from error
    return result.stdout


def repository_root(directory: Path) -> Path:
    value = os.fsdecode(git(directory, "rev-parse", "--show-toplevel")).rstrip("\r\n")
    return Path(value).resolve()


def local_file(root: Path, name: str) -> bool:
    path = root / name
    return _regular_file(path) and path.parent.resolve() == path.parent


def _regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


class RepositoryView(Protocol):
    @property
    def files(self) -> tuple[str, ...]: ...

    def read_config(self, name: str) -> bytes | None: ...

    def read_bytes(self, name: str, limit: int | None = None) -> bytes: ...

    def generated_attributes(self, paths: tuple[str, ...]) -> set[str]: ...


def generated_attributes(
    root: Path, names: tuple[str, ...], *options: str, index: Path | None = None, objects: Path | None = None,
) -> set[str]:
    if not names:
        return set()
    paths = b"\0".join(map(os.fsencode, names)) + b"\0"
    values = git(
        root, "-c", f"core.attributesFile={os.devnull}", "check-attr",
        *options, "--stdin", "-z", "linguist-generated", input_data=paths, index=index, objects=objects,
    ).split(b"\0")
    return {
        os.fsdecode(path)
        for path, _, value in zip(values[::3], values[1::3], values[2::3])
        if value in {b"set", b"true"}
    }


@dataclass(frozen=True)
class Repository:
    root: Path
    files: tuple[str, ...]

    @classmethod
    def open(cls, directory: Path) -> "Repository":
        root = repository_root(directory)
        names = git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")

        @cache
        def local_directory(path: Path) -> bool:
            # Git paths can cross symlinked directories or Windows junctions.
            return path.resolve() == path

        files = tuple(
            name
            for name in sorted({os.fsdecode(raw) for raw in names.split(b"\0") if raw})
            if _regular_file(root / name) and local_directory((root / name).parent)
        )
        return cls(root, files)

    def read_config(self, name: str) -> bytes | None:
        path = self.root / name
        if not path.exists() and not path.is_symlink():
            return None
        if not local_file(self.root, name):
            raise ValueError("expected a regular file in the repository root")
        return self.read_bytes(name)

    def read_bytes(self, name: str, limit: int | None = None) -> bytes:
        with (self.root / name).open("rb") as stream:
            return stream.read(-1 if limit is None else limit)

    def generated_attributes(self, paths: tuple[str, ...] | None = None) -> set[str]:
        return generated_attributes(self.root, self.files if paths is None else paths)
