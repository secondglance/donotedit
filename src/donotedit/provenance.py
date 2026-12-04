"""Source mapping and regeneration guidance, represented as data."""

import shlex
from dataclasses import dataclass
from enum import Enum


class Confidence(str, Enum):
    EXACT = "exact"
    LIKELY = "likely"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Regeneration:
    argv: tuple[str, ...]
    directory: str = "."

    def display(self) -> str:
        command = shlex.join(self.argv)
        if self.directory != ".":
            command += f" (from {shlex.quote(self.directory)})"
        return command


@dataclass(frozen=True)
class SourceMapping:
    sources: tuple[str, ...] = ()
    confidence: Confidence = Confidence.UNKNOWN
    regeneration: Regeneration | None = None

    def guidance(self) -> str:
        command = self.regeneration.display() if self.regeneration else None
        if not self.sources:
            return f"Source not identified. To regenerate, run: {command}." if command else "Source not identified."

        inputs = ", ".join(self.sources)
        prefix = "This file is generated from" if self.confidence == Confidence.EXACT else "Likely source:"
        action = "Edit that file" if len(self.sources) == 1 else "Edit the relevant source"
        if self.confidence == Confidence.LIKELY:
            action = "Confirm the source before editing"
        next_step = f"{action} and run: {command}." if command else f"{action}. Regeneration command not identified."
        return f"{prefix} {inputs}. {next_step}"
