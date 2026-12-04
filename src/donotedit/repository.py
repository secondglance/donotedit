"""Read working-tree files and attributes using Git's path semantics."""

import os
import stat
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path


class ScanError(Exception):
    """The scan cannot proceed."""


def git(directory: Path, *args: str, input_data: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            input=input_data,
            capture_output=True,
            check=True,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_ATTR_NOSYSTEM": "1"},
        )
    except FileNotFoundError as error:
        raise ScanError("Git is required to scan a repository.") from error
    except subprocess.CalledProcessError as error:
        raise ScanError(os.fsdecode(error.stderr).strip()) from error
    return result.stdout


def local_file(root: Path, name: str) -> bool:
    path = root / name
    return _regular_file(path) and path.parent.resolve() == path.parent


def _regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


@dataclass(frozen=True)
class Repository:
    root: Path
    files: tuple[str, ...]

    @classmethod
    def open(cls, directory: Path) -> "Repository":
        root = Path(os.fsdecode(git(directory, "rev-parse", "--show-toplevel")).rstrip("\r\n"))
        root = root.resolve()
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

    def generated_attributes(self) -> set[str]:
        if not self.files:
            return set()
        paths = b"\0".join(map(os.fsencode, self.files)) + b"\0"
        values = git(
            self.root,
            "-c",
            f"core.attributesFile={os.devnull}",
            "check-attr",
            "--stdin",
            "-z",
            "linguist-generated",
            input_data=paths,
        ).split(b"\0")
        return {
            os.fsdecode(path)
            for path, _, value in zip(values[::3], values[1::3], values[2::3])
            if value in {b"set", b"true"}
        }
