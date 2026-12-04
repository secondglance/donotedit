"""Read generator manifests as data and identify the outputs they declare."""

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

import yaml

from .config import matches
from .provenance import Regeneration
from .repository import RepositoryView

PROTOBUF = "protobuf"
GRPC = "gRPC"
OPENAPI = "OpenAPI Generator"
GRAPHQL = "GraphQL Code Generator"
PRISMA = "Prisma"
THRIFT = "Thrift"

_DATA_SUFFIXES = {".yaml", ".yml", ".json"}
_GRAPHQL_CONFIGS = {".graphqlrc", ".graphqlrc.yaml", ".graphqlrc.yml", ".graphqlrc.json"}
_STATIC_JS = re.compile(
    r"(?P<string>'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")|"
    r"(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|(?P<brace>[{}])"
)
_JS_CONFIG_START = re.compile(
    r"(?m)^\s*(?:(?:export\s+)?(?:const|let)\s+config\s*(?::\s*CodegenConfig\s*)?=|"
    r"export\s+default|module\.exports\s*=)\s*(?=\{)"
)
_PRISMA_GENERATOR = re.compile(r"(?ms)^\s*generator\s+\w+\s*\{([^}]*)\}")
_PRISMA_SETTING = re.compile(r'(?m)^\s*(provider|output)\s*=\s*"([^"\n]+)"')
_PROTO_OUTPUT = re.compile(
    r"^(?P<stem>.+?)(?P<grpc>_grpc\.pb\.go|_pb2_grpc\.py|\.grpc\.pb\.(?:cc|h))$|"
    r"^(?P<protobuf>.+?)(?:\.pb\.(?:go|cc|h)|_pb2\.(?:py|pyi)|_pb\.ts|_pb\.js|\.pb\.rs)$"
)
_THRIFT_OUTPUT = re.compile(r"^(.+?)(?:_types|_constants|_service|-types|-constants)\.[^.]+$")
_THRIFT_DIR = re.compile(r"^gen-(?:cpp|go|java|js|netstd|php|py|rb|rs|ts)$")
_SCRIPT_CONFIG_SUFFIXES = {".js", ".ts", ".mjs", ".mts", ".cjs", ".cts"}


@dataclass(frozen=True)
class Claim:
    generator: str
    evidence: str
    sources: tuple[str, ...] = ()
    exact: bool = False
    regeneration: Regeneration | None = None


@dataclass(frozen=True)
class BufOutput:
    directory: str
    generator: str
    manifest: str
    roots: tuple[str, ...]
    sources: tuple[str, ...]
    source_relative: bool


def proto_stem(file: str, family: str) -> str | None:
    match = _PROTO_OUTPUT.fullmatch(PurePosixPath(file).name)
    if match and (GRPC if match["grpc"] else PROTOBUF) == family:
        return match["stem"] or match["protobuf"]
    return None


def thrift_stem(file: str) -> str | None:
    name = PurePosixPath(file).name
    match = _THRIFT_OUTPUT.fullmatch(name)
    return match[1] if match else None


def matching_source(file: str, stem: str, files: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Find a unique input by stem, preferring one beside the artifact."""
    candidates = [source for source in files if PurePosixPath(source).stem == stem]
    nearby = [
        source for source in candidates
        if PurePosixPath(source).parent == PurePosixPath(file).parent
    ]
    choices = nearby or candidates
    return tuple(choices) if len(choices) == 1 else ()


def _relative(base: PurePosixPath, value: object) -> str | None:
    if (
        not isinstance(value, str)
        or not value
        or value.startswith(("/", "!"))
        or "\\" in value
        or "://" in value
        or PureWindowsPath(value).drive
    ):
        return None
    path = posixpath.normpath(str(base / value))
    if path != ".." and not path.startswith("../"):
        return path
    return None


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value: object) -> list:
    return value if isinstance(value, list) else []


def _source_patterns(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return list(value)
    return [
        key
        for entry in _items(value)
        for key in (list(entry) if isinstance(entry, dict) else [entry])
        if isinstance(key, str)
    ]


def _static_js_object(text: str) -> str:
    """Extract a literal, YAML-compatible JS/TS object without evaluating code."""
    text = _STATIC_JS.sub(lambda token: " " if token.lastgroup == "comment" else token[0], text)
    start = _JS_CONFIG_START.search(text)
    if not start:
        return ""
    depth = 0
    for token in _STATIC_JS.finditer(text, start.end()):
        if token.lastgroup == "brace":
            depth += 1 if token[0] == "{" else -1
            if depth == 0:
                return text[start.end():token.end()]
    return ""


def _data(text: str) -> dict:
    try:
        return _mapping(yaml.safe_load(text))
    except (yaml.YAMLError, RecursionError, ValueError):
        return {}


def _under(file: str, directory: str) -> bool:
    return directory == "." or file.startswith(directory + "/")


class Manifests:
    def __init__(self, repo: RepositoryView, candidates: tuple[str, ...]):
        self.repo = repo
        self.files = set(repo.files)
        self.candidates = set(candidates)
        self.claims: dict[str, list[Claim]] = defaultdict(list)
        self.proto_paths = [name for name in repo.files if name.endswith(".proto")]
        self.thrift_paths = [name for name in repo.files if name.endswith(".thrift")]
        self.buf_outputs: list[BufOutput] = []
        self.openapi_outputs: dict[str, list[Claim]] = defaultdict(list)
        self.prisma_outputs: dict[str, list[Claim]] = defaultdict(list)
        self.package_configs: dict[str, dict] = {}

        for name in repo.files:
            path = PurePosixPath(name)
            if path.name in {"buf.gen.yaml", "buf.gen.yml"}:
                self._buf(path)
            elif path.name == "openapitools.json" or (
                path.stem in {"openapi-generator", "openapi-generator-config", "swagger-codegen"}
                and path.suffix in _DATA_SUFFIXES
            ):
                self._openapi_config(path)
            elif path.name == "package.json" or path.name in _GRAPHQL_CONFIGS or (
                path.stem == "codegen" and path.suffix in _DATA_SUFFIXES | _SCRIPT_CONFIG_SUFFIXES
            ):
                self._graphql(path)
            elif path.suffix == ".prisma":
                self._prisma(path)

        for name in repo.files:
            if name == ".openapi-generator/FILES" or name.endswith("/.openapi-generator/FILES"):
                self._openapi_files(PurePosixPath(name))

    def _text(self, path: PurePosixPath) -> str:
        try:
            return self.repo.read_bytes(path.as_posix()).decode("utf-8-sig")
        except (OSError, UnicodeError):
            return ""

    def _sources(self, base: PurePosixPath, patterns: list[str]) -> tuple[str, ...]:
        included = set()
        excluded = set()
        for pattern in patterns:
            destination = excluded if pattern.startswith("!") else included
            normalized = _relative(base, pattern.removeprefix("!"))
            if normalized is not None:
                if normalized in self.files:
                    destination.add(normalized)
                elif any(character in normalized for character in "*?["):
                    destination.update(name for name in self.repo.files if matches(name, normalized))
        return tuple(sorted(included - excluded))

    def sources_from_header(self, file: str, hint: str) -> tuple[str, ...]:
        root_relative = _relative(PurePosixPath("."), hint)
        nearby = _relative(PurePosixPath(file).parent, hint)
        for candidate in (root_relative, nearby):
            if candidate in self.files:
                return (candidate,)
        if root_relative:
            suffix_matches = [
                name for name in self.repo.files if name.endswith("/" + root_relative)
            ]
            if len(suffix_matches) == 1:
                return tuple(suffix_matches)
        return ()

    def _add(self, output: str | None, claim: Claim) -> None:
        if output in self.candidates:
            self.claims[output].append(claim)

    def _buf(self, path: PurePosixPath) -> None:
        config = _data(self._text(path))
        module_path = path.with_name("buf.yaml")
        module = _data(self._text(module_path)) if module_path.as_posix() in self.files else {}
        inputs = [
            _relative(path.parent, _mapping(entry).get("directory"))
            for entry in _items(config.get("inputs"))
        ]
        modules = [
            _relative(path.parent, _mapping(entry).get("path"))
            for entry in _items(module.get("modules"))
        ]
        roots = tuple(root for root in (inputs or modules) if root is not None)
        if not inputs and not modules:
            roots = (path.parent.as_posix(),)
        proto_paths = tuple(
            source for source in self.proto_paths
            if any(_under(source, root) for root in roots)
        )
        for plugin in _items(config.get("plugins")):
            plugin = _mapping(plugin)
            output = _relative(path.parent, plugin.get("out"))
            identifiers = " ".join(
                plugin[key]
                for key in ("plugin", "name", "remote", "local", "protoc_builtin")
                if isinstance(plugin.get(key), str)
            ).lower()
            if output is not None and identifiers:
                family = GRPC if "grpc" in identifiers else PROTOBUF
                options = plugin.get("opt")
                options = options.split(",") if isinstance(options, str) else _items(options)
                source_relative = "paths=source_relative" in options
                self.buf_outputs.append(BufOutput(
                    output, family, path.as_posix(), roots, proto_paths, source_relative
                ))

    def _openapi_config(self, path: PurePosixPath) -> None:
        config = _data(self._text(path))
        if path.name == "openapitools.json":
            cli = _mapping(config.get("generator-cli"))
            configs = _mapping(cli.get("generators")).items()
        else:
            configs = [(None, config)]
        for key, entry in configs:
            entry = _mapping(entry)
            target = entry.get("output") or entry.get("outputDir")
            if isinstance(target, str):
                target = target.removeprefix("#{cwd}/")
                if "#{" in target or "${" in target:
                    continue
            output = _relative(path.parent, target)
            if output is not None:
                sources = self._sources(path.parent, _source_patterns(entry.get("inputSpec")))
                can_generate = (
                    isinstance(entry.get("generatorName"), str)
                    and isinstance(entry.get("inputSpec"), str)
                    and bool(entry.get("output" if path.name == "openapitools.json" else "outputDir"))
                )
                command = None
                if can_generate and isinstance(key, str):
                    command = ("openapi-generator-cli", "generate", "--generator-key", key)
                elif can_generate and key is None:
                    executable = "swagger-codegen" if path.stem == "swagger-codegen" else "openapi-generator"
                    command = (executable, "generate", "-c", path.name)
                regeneration = Regeneration(command, path.parent.as_posix()) if command else None
                self.openapi_outputs[output].append(
                    Claim(OPENAPI, path.as_posix(), sources, exact=bool(command), regeneration=regeneration)
                )

    def _openapi_files(self, path: PurePosixPath) -> None:
        output = path.parent.parent
        claims = self.openapi_outputs.get(output.as_posix(), [])
        for line in self._text(path).splitlines():
            file = _relative(output, line)
            if file and _under(file, output.as_posix()):
                self._add(file, Claim(OPENAPI, path.as_posix()))
                for claim in claims:
                    self._add(file, claim)

    def _graphql(self, path: PurePosixPath) -> None:
        text = self._text(path)
        if path.suffix in _SCRIPT_CONFIG_SUFFIXES:
            text = _static_js_object(text)
        config = _data(text)
        if path.name == "package.json":
            self.package_configs[path.as_posix()] = config
            config = _mapping(config.get("codegen"))
        elif path.name in _GRAPHQL_CONFIGS:
            config = _mapping(_mapping(config.get("extensions")).get("codegen"))
        for target, options in _mapping(config.get("generates")).items():
            output = _relative(path.parent, target)
            if not output:
                continue
            options = _mapping(options)
            patterns = [
                pattern
                for entry in (config, options)
                for key in ("schema", "documents")
                for pattern in _source_patterns(entry.get(key))
            ]
            argv = ("graphql-codegen",)
            if path.name != "package.json":
                argv += ("--config", path.name)
            command = Regeneration(argv, path.parent.as_posix())
            claim = Claim(GRAPHQL, path.as_posix(), self._sources(path.parent, patterns), True, command)
            if options.get("preset") == "client":
                names = ["graphql.ts", "gql.ts", "index.ts"]
                if _mapping(options.get("presetConfig")).get("fragmentMasking") is not False:
                    names.append("fragment-masking.ts")
                for name in names:
                    self._add(posixpath.join(output, name).removeprefix("./"), claim)
            else:
                self._add(output, claim)

    def _prisma(self, path: PurePosixPath) -> None:
        for block in _PRISMA_GENERATOR.findall(self._text(path)):
            settings = dict(_PRISMA_SETTING.findall(block))
            output = _relative(path.parent, settings.get("output"))
            provider = settings.get("provider")
            if output is None or provider not in {"prisma-client", "prisma-client-js"}:
                continue
            source = path.as_posix()
            command = Regeneration(("prisma", "generate", "--schema", source))
            claim = Claim(PRISMA, source, (source,), True, command)
            # A generated copy of schema.prisma can carry the original generator
            # block. It cannot declare itself as its own output.
            if not _under(source, output) and output != path.parent.as_posix():
                self.prisma_outputs[output].append(claim)
            names = (
                ("client.ts", "browser.ts", "enums.ts", "models.ts", "commonInputTypes.ts")
                if provider == "prisma-client"
                else ("index.js", "index.d.ts", "client.js", "client.d.ts", "schema.prisma")
            )
            for name in names:
                file = posixpath.join(output, name).removeprefix("./")
                if file != source:
                    self._add(file, claim)

    def for_file(self, file: str, family: str | None) -> list[Claim]:
        claims = list(self.claims.get(file, ()))
        if family == OPENAPI:
            outputs = [output for output in self.openapi_outputs if _under(file, output)]
            if outputs:
                closest = max(outputs, key=lambda output: len(PurePosixPath(output).parts))
                claims.extend(self.openapi_outputs[closest])
        if family == PRISMA:
            outputs = [output for output in self.prisma_outputs if _under(file, output)]
            if outputs:
                closest = max(outputs, key=lambda output: len(PurePosixPath(output).parts))
                claims.extend(self.prisma_outputs[closest])

        for output in self.buf_outputs:
            if not _under(file, output.directory):
                continue
            stem = proto_stem(file, output.generator)
            if stem or family == output.generator:
                exact = self._buf_source(file, stem, output) if stem and output.source_relative else ()
                sources = exact or (matching_source(file, stem, output.sources) if stem else ())
                if sources or family == output.generator:
                    path = PurePosixPath(output.manifest)
                    argv = ("buf", "generate")
                    if path.name != "buf.gen.yaml":
                        argv += ("--template", path.name)
                    claims.append(Claim(output.generator, output.manifest, sources, bool(exact),
                                        Regeneration(argv, path.parent.as_posix())))
        thrift = thrift_stem(file)
        if thrift and (family == THRIFT or any(_THRIFT_DIR.fullmatch(part) for part in file.split("/")[:-1])):
            sources = matching_source(file, thrift, self.thrift_paths)
            if sources:
                claims.append(Claim(THRIFT, sources[0], sources))
        return list(dict.fromkeys(claims))

    @staticmethod
    def _buf_source(file: str, stem: str, output: BufOutput) -> tuple[str, ...]:
        candidates = set()
        for root in output.roots:
            relative = PurePosixPath(file).relative_to(output.directory)
            source = (PurePosixPath(root) / relative.with_name(stem + ".proto")).as_posix()
            if source in output.sources:
                candidates.add(source)
        return tuple(candidates) if len(candidates) == 1 else ()
