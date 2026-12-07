"""Verify committed artifacts by regenerating them in an offline container."""

import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import uuid4

from .changes import Snapshot, committed_snapshot
from .discovery import scan
from .provenance import Regeneration
from .repository import repository_root

_ARCHIVE_LIMIT = 192 * 1024 * 1024
_TIMEOUT = 120

# The image provides sh and tar. The generator is passed as positional args,
# and its output cannot accidentally become part of the artifact archive.
_REGENERATE = r"""
set -f
cd /workspace && tar -xf - || exit 70
targets=$1
directory=$2
shift 2
while IFS= read -r path; do
    rm -f "./$path" || exit 70
done <<EOF
$targets
EOF
(cd "/workspace/$directory" && "$@") </dev/null >/dev/null 2>&1 || exit 71

set --
while IFS= read -r path; do
    part="./$path"
    while [ "$part" != . ]; do
        [ ! -L "$part" ] || exit 72
        part=$(dirname "$part")
    done
    if [ -f "./$path" ]; then
        set -- "$@" "./$path"
    elif [ -e "./$path" ]; then
        exit 72
    fi
done <<EOF
$targets
EOF
if [ "$#" -eq 0 ]; then
    # BusyBox tar refuses to create an empty archive. Its end marker is two zero blocks.
    dd if=/dev/zero bs=512 count=2 2>/dev/null || exit 72
else
    tar -cf - "$@" || exit 72
fi
"""


class SandboxUnavailable(Exception):
    """Regeneration could not safely produce a result."""


@dataclass(frozen=True)
class Freshness:
    path: str
    status: str
    reason: str = ""


def _archive_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(path.parts) and not path.is_absolute() and path.as_posix() == value
        and ".." not in path.parts and not any(part.lower() == ".git" for part in path.parts)
        and not any(character in value for character in "\r\n\0")
    )


def _write_snapshot(snapshot: Snapshot, stream: BinaryIO) -> None:
    remaining = _ARCHIVE_LIMIT
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for path in snapshot.files:
            if not _archive_path(path):
                raise SandboxUnavailable("The committed snapshot contains a path the sandbox cannot represent.")
            content = snapshot.read_bytes(path, remaining + 1)
            remaining -= len(content)
            if remaining < 0:
                raise SandboxUnavailable("The committed snapshot exceeds the sandbox size limit.")
            member = tarfile.TarInfo(path)
            member.size = len(content)
            member.mode = 0o755 if snapshot.entries[path][0] == b"100755" else 0o644
            archive.addfile(member, io.BytesIO(content))


@dataclass(frozen=True)
class DockerSandbox:
    executable: Path
    image_id: str

    @classmethod
    def open(cls, root: Path, image: str | None) -> "DockerSandbox":
        if not image:
            raise SandboxUnavailable("No sandbox image selected. Use --image with a trusted local Linux image.")
        executable = shutil.which("docker")
        if executable is None or not Path(executable).is_absolute():
            raise SandboxUnavailable("Docker is required to run the generator in a sandbox.")
        docker = Path(executable).resolve()
        if docker.is_relative_to(root):
            raise SandboxUnavailable("The Docker executable must be outside the repository.")
        try:
            result = subprocess.run(
                [str(docker), "image", "inspect", "--format", "{{json .}}", "--", image],
                cwd=docker.parent, capture_output=True, timeout=15, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SandboxUnavailable("Could not reach Docker to inspect the local sandbox image.") from error
        if result.returncode:
            raise SandboxUnavailable("Could not inspect the sandbox image. Check Docker and the local image.")
        try:
            details = json.loads(result.stdout)
            image_id = details["Id"]
            image_os = details["Os"]
            volumes = details["Config"].get("Volumes")
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise SandboxUnavailable("Docker did not return usable sandbox image metadata.") from error
        if not isinstance(image_id, str) or not re.fullmatch("sha256:[a-f0-9]{64}", image_id):
            raise SandboxUnavailable("Docker did not return a usable sandbox image ID.")
        if image_os != "linux" or volumes:
            raise SandboxUnavailable("The sandbox needs a Linux image without image-declared volumes.")
        return cls(docker, image_id)

    def regenerate(
        self, snapshot: BinaryIO, command: Regeneration, paths: tuple[str, ...],
    ) -> dict[str, str]:
        if command.directory != "." and not _archive_path(command.directory):
            raise SandboxUnavailable("The regeneration directory is outside the sandbox or unsupported.")
        if not command.argv or not command.argv[0] or any("\0" in arg for arg in command.argv):
            raise SandboxUnavailable("The regeneration command has invalid arguments.")
        name = f"donotedit-{uuid4().hex}"
        args = [
            str(self.executable), "run", "--rm", "--name", name, "--interactive",
            "--pull=never", "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--no-healthcheck", "--log-driver=none",
            "--pids-limit=128", "--memory=512m", "--cpus=2", "--user=65534:65534",
            "--tmpfs=/workspace:rw,exec,nosuid,nodev,size=256m,mode=1777",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
            "--env=HOME=/tmp", "--workdir=/workspace", "--entrypoint=/bin/sh", self.image_id,
            "-c", _REGENERATE, "donotedit", "\n".join(paths), command.directory, *command.argv,
        ]
        snapshot.seek(0)
        with TemporaryFile() as output:
            try:
                result = subprocess.run(
                    args, cwd=self.executable.parent, stdin=snapshot, stdout=output,
                    stderr=subprocess.DEVNULL, timeout=_TIMEOUT, check=False,
                )
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                try:
                    cleanup = subprocess.run(
                        [str(self.executable), "rm", "--force", name], cwd=self.executable.parent,
                        capture_output=True, timeout=15, check=False,
                    )
                    removed = cleanup.returncode == 0 or b"No such container" in cleanup.stderr
                except (OSError, subprocess.TimeoutExpired):
                    removed = False
                if isinstance(error, KeyboardInterrupt):
                    raise
                if not removed:
                    raise SandboxUnavailable("Regeneration timed out and Docker cleanup could not be confirmed.") from error
                raise SandboxUnavailable("Regeneration exceeded the sandbox time limit.") from error
            except OSError as error:
                raise SandboxUnavailable("Docker could not launch the sandbox.") from error
            if result.returncode:
                reason = {
                    70: "Could not prepare the committed files in the sandbox.",
                    71: "The generator failed in the sandbox. Check the command and installed tools.",
                    72: "The sandbox could not collect regular regenerated output files.",
                }.get(result.returncode, f"Docker did not complete sandbox regeneration (exit {result.returncode}).")
                raise SandboxUnavailable(reason)
            output.seek(0)
            return _read_output(output, set(paths))


def _read_output(output: BinaryIO, expected: set[str]) -> dict[str, str]:
    hashes = {}
    try:
        with tarfile.open(fileobj=output, mode="r|") as archive:
            for member in archive:
                name = member.name.removeprefix("./")
                if name not in expected or name in hashes or not member.isreg():
                    raise SandboxUnavailable("The sandbox returned an unexpected or non-regular output.")
                stream = archive.extractfile(member)
                assert stream is not None
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
                hashes[name] = digest.hexdigest()
    except tarfile.TarError as error:
        raise SandboxUnavailable("The sandbox returned an invalid archive.") from error
    return hashes


def verify(directory: Path, image: str | None) -> tuple[Freshness, ...]:
    root = repository_root(directory)
    with committed_snapshot(root) as snapshot:
        artifacts = scan(snapshot)
        groups: dict[Regeneration, list[str]] = defaultdict(list)
        results = {}
        for artifact in artifacts:
            if artifact.regeneration is None:
                results[artifact.path] = Freshness(artifact.path, "skipped", "Regeneration command is unknown.")
            else:
                groups[artifact.regeneration].append(artifact.path)

        if groups:
            with TemporaryFile() as archive:
                try:
                    sandbox = DockerSandbox.open(root, image)
                    _write_snapshot(snapshot, archive)
                except SandboxUnavailable as error:
                    for paths in groups.values():
                        results.update((path, Freshness(path, "skipped", str(error))) for path in paths)
                else:
                    for command, paths in groups.items():
                        try:
                            regenerated = sandbox.regenerate(archive, command, tuple(paths))
                        except SandboxUnavailable as error:
                            results.update((path, Freshness(path, "skipped", str(error))) for path in paths)
                            continue
                        for path in paths:
                            committed = hashlib.sha256(snapshot.read_bytes(path)).hexdigest()
                            if path not in regenerated:
                                results[path] = Freshness(path, "stale", "The generator did not recreate this file.")
                            elif regenerated[path] != committed:
                                results[path] = Freshness(path, "stale", "Regenerated bytes differ from HEAD.")
                            else:
                                results[path] = Freshness(path, "current")
        return tuple(results[item.path] for item in artifacts)
