"""Find literal generation recipes in package scripts and Makefile targets."""

import re
import shlex
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from .manifests import (
    GRAPHQL, GRPC, OPENAPI, PRISMA, PROTOBUF, THRIFT,
    Claim, Manifests, _relative, _under, proto_stem, thrift_stem,
)
from .provenance import Regeneration

_MAKE_NAMES = ("GNUmakefile", "makefile", "Makefile")
_TARGET = re.compile(r"^([\w./-]+)\s*:(?![=:])")
_SCRIPT_NAME = re.compile(r"^[\w][\w.:-]*$")
_PROTOC_OUTPUTS = {
    "--go_out": (PROTOBUF, (".pb.go",)),
    "--python_out": (PROTOBUF, ("_pb2.py",)),
    "--pyi_out": (PROTOBUF, ("_pb2.pyi",)),
    "--cpp_out": (PROTOBUF, (".pb.cc", ".pb.h")),
    "--go-grpc_out": (GRPC, ("_grpc.pb.go",)),
    "--grpc_python_out": (GRPC, ("_pb2_grpc.py",)),
    "--grpc_out": (GRPC, (".grpc.pb.cc", ".grpc.pb.h")),
}


@dataclass(frozen=True)
class Recipe:
    generator: str
    regeneration: Regeneration
    manifest: str | None = None
    key: str | None = None
    output: str | None = None
    sources: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = ()
    source_roots: tuple[str, ...] = ()

    def matches_manifest(self, claim: Claim) -> bool:
        if self.manifest != claim.evidence or self.generator != claim.generator or claim.regeneration is None:
            return False
        if self.generator != PRISMA and self.regeneration.directory != claim.regeneration.directory:
            return False
        argv = claim.regeneration.argv
        key = argv[-1] if len(argv) > 2 and argv[-2] == "--generator-key" else None
        return self.key is None or self.key == key

    def direct_claim(self, file: str, hint: tuple[str, ...]) -> Claim | None:
        if self.output is None or not _under(file, self.output):
            return None
        if self.suffixes and not file.endswith(self.suffixes):
            return None
        if self.generator == OPENAPI:
            sources = self.sources
        else:
            stem = thrift_stem(file) if self.generator == THRIFT else proto_stem(file, self.generator)
            annotated = tuple(source for source in hint if source in self.sources)
            matches = tuple(source for source in self.sources if PurePosixPath(source).stem == stem)
            sources = annotated or matches
        if len(sources) != 1:
            return None
        exact = not self.suffixes or self._source_relative_output(file, sources[0], self.output)
        return Claim(self.generator, " ".join(self.regeneration.argv), sources, exact, self.regeneration)

    def _source_relative_output(self, file: str, source: str, output: str) -> bool:
        # Protoc uses the first include root that contains an input.
        for root in self.source_roots:
            if _under(source, root):
                relative = PurePosixPath(source).relative_to(root)
                expected = PurePosixPath(output) / relative.parent
                stem = relative.stem.replace("-", "_") if file.endswith((".py", ".pyi")) else relative.stem
                return expected == PurePosixPath(file).parent and proto_stem(file, self.generator) == stem
        return False


def _make_targets(text: str) -> Iterator[tuple[str, list[str]]]:
    target = None
    lines: list[str] = []
    for line in re.sub(r"\\\r?\n\s*", " ", text).splitlines():
        if line.startswith("\t") and target:
            lines.append(line.strip().lstrip("@+-").lstrip())
        elif line.strip() and not line.lstrip().startswith("#"):
            if target and lines:
                yield target, lines
            match = _TARGET.match(line)
            target = match[1] if match else None
            lines = []
    if target and lines:
        yield target, lines


def _literal_commands(lines: list[str]) -> list[list[str]]:
    commands = []
    for line in lines:
        if any(character in line for character in ("$", "`", "\n", "\r")):
            return []
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|<>()")
            lexer.whitespace_split = True
            lexer.commenters = ""
            words = list(lexer)
        except ValueError:
            return []
        if any(word and all(char in ";&|<>()" for char in word) and word != "&&" for word in words):
            return []
        words.append("&&")
        segment = []
        for word in words:
            if word != "&&":
                segment.append(word)
            elif segment:
                commands.append(segment)
                segment = []
    if any(command[0] in {"cd", "pushd", "popd"} for command in commands):
        return []
    return commands


def _unwrap(words: list[str]) -> list[str]:
    if words[0] == "npx":
        return words[2:] if len(words) > 1 and words[1] in {"--no-install", "--yes", "-y"} else words[1:]
    if words[:2] in (["npm", "exec"], ["pnpm", "exec"], ["yarn", "exec"]):
        return words[3:] if len(words) > 2 and words[2] == "--" else words[2:]
    return words


def _option(words: list[str], *options: str) -> str | None:
    for index, word in enumerate(words):
        name, equal, value = word.partition("=")
        if name in options:
            if equal:
                return value
            if index + 1 < len(words) and not words[index + 1].startswith("-"):
                return words[index + 1]
    return None


def _only_option(words: list[str], *options: str) -> bool:
    if not words:
        return True
    name, equal, value = words[0].partition("=")
    if name not in options:
        return False
    if equal:
        return len(words) == 1 and bool(value)
    return len(words) == 2 and bool(words[1]) and not words[1].startswith("-")


class Recipes:
    def __init__(self, manifests: Manifests):
        self.files = manifests.files
        self.by_family: dict[str, list[Recipe]] = defaultdict(list)
        for name, config in manifests.package_configs.items():
            path = PurePosixPath(name)
            scripts = config.get("scripts")
            if not isinstance(scripts, dict):
                continue
            manager = self._package_manager(path.parent, config.get("packageManager"))
            for script, body in scripts.items():
                if isinstance(script, str) and _SCRIPT_NAME.fullmatch(script) and isinstance(body, str):
                    self._add(path.parent, (manager, "run", script), [body])
        for name in manifests.repo.files:
            path = PurePosixPath(name)
            if path.name not in _MAKE_NAMES:
                continue
            for target, body in _make_targets(manifests._text(path)):
                if not target.startswith("."):
                    flags = () if path.name == "Makefile" else ("-f", path.name)
                    self._add(path.parent, ("make", *flags, target), body)

    def _package_manager(self, directory: PurePosixPath, setting: object) -> str:
        if isinstance(setting, str):
            manager = setting.split("@", 1)[0]
            if manager in {"npm", "pnpm", "yarn", "bun"}:
                return manager
        for parent in (directory, *directory.parents):
            for lock, manager in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                                  ("package-lock.json", "npm"), ("bun.lock", "bun")):
                if (parent / lock).as_posix() in self.files:
                    return manager
        return "npm"

    def _add(self, base: PurePosixPath, argv: tuple[str, ...], lines: list[str]) -> None:
        command = Regeneration(argv, base.as_posix())
        for segment in _literal_commands(lines):
            words = _unwrap(segment)
            if not words:
                continue
            for recipe in self._read(base, command, words):
                self.by_family[recipe.generator].append(recipe)

    def _read(self, base: PurePosixPath, command: Regeneration, words: list[str]) -> Iterator[Recipe]:
        tool, *args = words
        if tool == "buf" and args[:1] == ["generate"] and _only_option(args[1:], "--template"):
            manifest = _relative(base, _option(args[1:], "--template") or "buf.gen.yaml")
            if manifest in self.files:
                yield Recipe(PROTOBUF, command, manifest)
                yield Recipe(GRPC, command, manifest)
        elif tool in {"graphql-codegen", "graphql-code-generator"} and _only_option(args, "-c", "--config"):
            explicit = _option(args, "-c", "--config")
            if explicit:
                config = _relative(base, explicit)
            else:
                configs = sorted(
                    name for name in self.files if PurePosixPath(name).parent == base
                    and (PurePosixPath(name).stem == "codegen"
                         or PurePosixPath(name).name.startswith(".graphqlrc"))
                )
                config = configs[0] if len(configs) == 1 else None
                if not configs:
                    config = (base / "package.json").as_posix()
            if config in self.files:
                yield Recipe(GRAPHQL, command, config)
        elif tool == "prisma" and args[:1] == ["generate"] and _only_option(args[1:], "--schema"):
            schema = _option(args[1:], "--schema")
            if schema:
                config = _relative(base, schema)
                if config not in self.files:
                    config = _relative(base, schema.rstrip("/") + "/schema.prisma")
            elif (base / "prisma.config.ts").as_posix() not in self.files:
                config = next((name for name in (
                    (base / "prisma/schema.prisma").as_posix(), (base / "schema.prisma").as_posix()
                ) if name in self.files), None)
            else:
                config = None
            if config in self.files:
                yield Recipe(PRISMA, command, config)
        elif tool in {"openapi-generator", "openapi-generator-cli", "swagger-codegen"} and args[:1] == ["generate"]:
            config = _option(args[1:], "-c", "--config")
            key = _option(args[1:], "--generator-key")
            if _only_option(args[1:], "-c", "--config", "--generator-key"):
                manifest = _relative(base, config or "openapitools.json")
                if manifest in self.files:
                    yield Recipe(OPENAPI, command, manifest, key)
            else:
                source = _relative(base, _option(args[1:], "-i", "--input-spec"))
                output = _relative(base, _option(args[1:], "-o", "--output"))
                if source in self.files and output and _option(args[1:], "-g", "--generator-name"):
                    yield Recipe(OPENAPI, command, output=output, sources=(source,))
        elif tool == "thrift":
            sources = self._inputs(base, args, ".thrift")
            language = (_option(args, "--gen", "-gen") or "").split(":", 1)[0]
            direct = _option(args, "-out")
            parent = _option(args, "-o") or "."
            output = _relative(base, direct or f"{parent}/gen-{language}")
            if sources and output and re.fullmatch(r"[a-z][a-z0-9]*", language):
                yield Recipe(THRIFT, command, output=output, sources=sources)
        elif tool == "protoc" or (
            tool in {"python", "python3"} and args[:2] == ["-m", "grpc_tools.protoc"]
        ):
            roots = self._proto_roots(base, args)
            sources = self._inputs(base, args, ".proto", roots)
            for flag, (generator, suffixes) in _PROTOC_OUTPUTS.items():
                raw = _option(args, flag)
                if raw and sources:
                    parameters, separator, target = raw.rpartition(":")
                    output = _relative(base, target if separator else raw)
                    options = _option(args, flag.removesuffix("_out") + "_opt") or ""
                    source_relative = (
                        flag not in {"--go_out", "--go-grpc_out"}
                        or "paths=source_relative" in (parameters + "," + options).split(",")
                    )
                    if output is not None:
                        yield Recipe(generator, command, output=output, sources=sources, suffixes=suffixes,
                                     source_roots=roots if source_relative else ())

    @staticmethod
    def _proto_roots(base: PurePosixPath, args: list[str]) -> tuple[str, ...]:
        include_dirs = []
        for index, word in enumerate(args):
            if word in {"-I", "--proto_path"}:
                if index + 1 < len(args):
                    include_dirs.append(args[index + 1])
            elif word.startswith("-I"):
                include_dirs.append(word[2:])
            elif word.startswith("--proto_path="):
                include_dirs.append(word.partition("=")[2])
        if not include_dirs:
            return (base.as_posix(),)
        return tuple(path for value in include_dirs if (path := _relative(base, value)) is not None)

    def _inputs(
        self, base: PurePosixPath, words: list[str], suffix: str, roots: tuple[str, ...] = ()
    ) -> tuple[str, ...]:
        paths = set()
        for word in words:
            if word.startswith("-") or not word.endswith(suffix):
                continue
            for directory in (base, *(PurePosixPath(root) for root in roots)):
                path = _relative(directory, word)
                if path in self.files:
                    paths.add(path)
                    break
        return tuple(sorted(paths))
