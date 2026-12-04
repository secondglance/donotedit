"""Read generator manifests as data and identify the outputs they declare."""

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

import yaml

from .config import matches
from .repository import Repository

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
    def __init__(self, repo: Repository):
        self.repo = repo
        self.files = set(repo.files)
        self.claims: dict[str, list[Claim]] = defaultdict(list)
        self.proto_paths = [name for name in repo.files if name.endswith(".proto")]
        self.thrift_paths = [name for name in repo.files if name.endswith(".thrift")]
        self.buf_outputs: list[tuple[str, str, str, list[str]]] = []
        self.openapi_outputs: dict[str, list[Claim]] = defaultdict(list)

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
            return (self.repo.root / path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return ""

    def _sources(self, base: PurePosixPath, patterns: list[str]) -> tuple[str, ...]:
        paths = set()
        for pattern in patterns:
            normalized = _relative(base, pattern)
            if normalized is not None:
                if normalized in self.files:
                    paths.add(normalized)
                elif any(character in normalized for character in "*?["):
                    paths.update(name for name in self.repo.files if matches(name, normalized))
        return tuple(sorted(paths))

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
        if output in self.files:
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
        proto_paths = [
            source for source in self.proto_paths
            if not roots or any(_under(source, root) for root in roots)
        ]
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
                self.buf_outputs.append((output, family, path.as_posix(), proto_paths))

    def _openapi_config(self, path: PurePosixPath) -> None:
        config = _data(self._text(path))
        if path.name == "openapitools.json":
            cli = _mapping(config.get("generator-cli"))
            configs = _mapping(cli.get("generators")).values()
        else:
            configs = [config]
        for entry in configs:
            entry = _mapping(entry)
            output = _relative(path.parent, entry.get("output") or entry.get("outputDir"))
            if output is not None:
                sources = self._sources(path.parent, _source_patterns(entry.get("inputSpec")))
                self.openapi_outputs[output].append(Claim(OPENAPI, path.as_posix(), sources))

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
            claim = Claim(GRAPHQL, path.as_posix(), self._sources(path.parent, patterns))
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
            claim = Claim(PRISMA, path.as_posix(), (path.as_posix(),))
            names = (
                ("client.ts", "browser.ts", "enums.ts", "models.ts", "commonInputTypes.ts")
                if provider == "prisma-client"
                else ("index.js", "index.d.ts", "client.js", "client.d.ts", "schema.prisma")
            )
            for name in names:
                self._add(posixpath.join(output, name).removeprefix("./"), claim)

    def for_file(self, file: str, family: str | None) -> list[Claim]:
        claims = list(self.claims.get(file, ()))
        if family == OPENAPI:
            outputs = [output for output in self.openapi_outputs if _under(file, output)]
            if outputs:
                closest = max(outputs, key=lambda output: len(PurePosixPath(output).parts))
                claims.extend(self.openapi_outputs[closest])

        name = PurePosixPath(file).name
        proto = _PROTO_OUTPUT.fullmatch(name)
        if proto:
            proto_family = GRPC if proto["grpc"] else PROTOBUF
            stem = proto["stem"] or proto["protobuf"]
            for output, plugin, manifest, proto_paths in self.buf_outputs:
                if proto_family != plugin or not _under(file, output):
                    continue
                sources = self._matching_source(file, stem, proto_paths)
                if sources or family == plugin:
                    claims.append(Claim(plugin, manifest, sources))
        thrift = _THRIFT_OUTPUT.fullmatch(name)
        if thrift and (family == THRIFT or any(_THRIFT_DIR.fullmatch(part) for part in file.split("/")[:-1])):
            sources = self._matching_source(file, thrift[1], self.thrift_paths)
            if sources:
                claims.append(Claim(THRIFT, sources[0], sources))
        return claims

    @staticmethod
    def _matching_source(file: str, stem: str, files: list[str]) -> tuple[str, ...]:
        candidates = [source for source in files if PurePosixPath(source).stem == stem]
        nearby = [
            source for source in candidates
            if PurePosixPath(source).parent == PurePosixPath(file).parent
        ]
        choices = nearby or candidates
        return tuple(choices) if len(choices) == 1 else ()
