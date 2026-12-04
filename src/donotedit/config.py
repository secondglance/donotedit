"""Load repository-local discovery overrides."""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import PurePosixPath, PureWindowsPath

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from .repository import Repository, ScanError, local_file


def matches(path: str, pattern: str) -> bool:
    """Match a repository-relative glob, with ** spanning zero or more directories."""
    if not any(character in pattern for character in "*?["):
        return path == pattern
    parts = tuple(path.split("/"))
    pattern_parts = tuple(pattern.split("/"))

    @lru_cache(maxsize=None)
    def match(path_index: int, pattern_index: int) -> bool:
        if pattern_index == len(pattern_parts):
            return path_index == len(parts)
        segment = pattern_parts[pattern_index]
        if segment == "**":
            return match(path_index, pattern_index + 1) or (
                path_index < len(parts) and match(path_index + 1, pattern_index)
            )
        return (
            path_index < len(parts)
            and fnmatchcase(parts[path_index], segment)
            and match(path_index + 1, pattern_index + 1)
        )

    return match(0, 0)


@dataclass(frozen=True)
class CustomGenerator:
    name: str
    artifacts: tuple[str, ...]
    sources: tuple[str, ...]
    command: tuple[str, ...]


@dataclass(frozen=True)
class Configuration:
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    generators: tuple[CustomGenerator, ...] = ()

    @classmethod
    def read(cls, repo: Repository) -> "Configuration":
        name = ".donotedit.toml"
        path = repo.root / name
        if not path.exists() and not path.is_symlink():
            return cls()
        try:
            if not local_file(repo.root, name):
                raise ValueError("expected a regular file in the repository root")
            with path.open("rb") as stream:
                raw = tomllib.load(stream)
            _check_keys(raw, {"discovery", "generators"}, "root")
            discovery = raw.get("discovery", {})
            _check_keys(discovery, {"include", "exclude"}, "discovery")
            generators = raw.get("generators", {})
            if not isinstance(generators, dict):
                raise ValueError("generators must be a table")
            return cls(
                _strings(discovery, "include", paths=True),
                _strings(discovery, "exclude", paths=True),
                tuple(_generator(key, value) for key, value in generators.items()),
            )
        except (OSError, ValueError) as error:
            raise ScanError(f"{name}: {error}") from error


def _check_keys(value: object, allowed: set[str], label: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a table")
    unknown = sorted(value.keys() - allowed)
    if unknown:
        raise ValueError(f"unknown key in {label}: {unknown[0]}")


def _strings(table: dict, key: str, *, paths: bool = False) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"{key} must be an array of nonempty strings")
    if not paths:
        return tuple(value)
    normalized = []
    for item in value:
        path = PurePosixPath(item)
        if path.is_absolute() or PureWindowsPath(item).drive or "\\" in item or ".." in path.parts:
            raise ValueError(f"{key} must use repository-relative paths: {item!r}")
        normalized.append(path.as_posix())
    return tuple(normalized)


def _generator(name: str, value: object) -> CustomGenerator:
    _check_keys(value, {"artifacts", "sources", "command"}, f"generators.{name}")
    artifacts = _strings(value, "artifacts", paths=True)
    if not artifacts:
        raise ValueError(f"generators.{name}.artifacts must contain at least one pattern")
    return CustomGenerator(name, artifacts, _strings(value, "sources", paths=True), _strings(value, "command"))
