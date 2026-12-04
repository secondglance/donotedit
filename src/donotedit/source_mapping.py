"""Resolve generated artifacts to source inputs and regeneration commands."""

import re
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import TypeVar

from .manifests import (
    GRAPHQL, GRPC, OPENAPI, PRISMA, PROTOBUF, THRIFT,
    Claim, Manifests, _under, matching_source, proto_stem, thrift_stem,
)
from .provenance import Confidence, Regeneration, SourceMapping
from .recipes import Recipes

_SCHEMA_NAMES = {
    OPENAPI: {"openapi.yaml", "openapi.yml", "openapi.json", "swagger.yaml", "swagger.yml", "swagger.json"},
    GRAPHQL: {"schema.graphql", "schema.gql", "schema.graphqls"},
    PRISMA: {"schema.prisma"},
}
_GRAPHQL_OUTPUT = re.compile(r"(?:[.-](?:generated|gen|graphql))$")
_Choice = TypeVar("_Choice")


def _unique(choices: Iterable[_Choice]) -> _Choice | None:
    unique = set(choices)
    return next(iter(unique)) if len(unique) == 1 else None


class SourceMapper:
    def __init__(self, manifests: Manifests):
        self.manifests = manifests
        self.recipes = Recipes(manifests)
        self.schemas = {family: [] for family in _SCHEMA_NAMES}
        self.graphql_inputs = []
        for name in manifests.repo.files:
            path = PurePosixPath(name)
            for family, names in _SCHEMA_NAMES.items():
                if path.name in names:
                    self.schemas[family].append(name)
            if path.suffix in {".graphql", ".gql", ".graphqls"}:
                self.graphql_inputs.append(name)

    def resolve(
        self, file: str, family: str | None, claims: list[Claim], source_hint: str | None
    ) -> SourceMapping:
        recipes = self.recipes.by_family.get(family, []) if family else []
        hint = self.manifests.sources_from_header(file, source_hint) if source_hint else ()
        declared = [claim for claim in claims if claim.generator == family]
        direct = [claim for recipe in recipes if (claim := recipe.direct_claim(file, hint))]

        authoritative = [claim for claim in declared + direct if claim.exact]
        exact = {claim.sources for claim in authoritative if claim.sources}
        if exact:
            if len(exact) == 1:
                sources, = exact
                if hint and any(source not in sources for source in hint):
                    return SourceMapping()
            elif hint in exact:
                sources = hint
            else:
                return SourceMapping()
            confidence = Confidence.EXACT
            relevant = [claim for claim in authoritative if claim.sources == sources]
        else:
            probable = {claim.sources for claim in declared + direct if claim.sources}
            if hint:
                sources = hint
            elif source_hint:
                sources = ()
            elif len(probable) > 1:
                return SourceMapping()
            elif probable:
                sources, = probable
            elif authoritative:
                sources = ()
            else:
                sources = self._convention(file, family)
            confidence = Confidence.LIKELY if sources else Confidence.UNKNOWN
            relevant = [claim for claim in declared + direct if not claim.sources or claim.sources == sources]

        wrappers = [
            recipe.regeneration
            for recipe in recipes
            if any(recipe.matches_manifest(claim) for claim in relevant)
        ]
        wrappers.extend(claim.regeneration for claim in direct if claim in relevant)
        canonical = [claim.regeneration for claim in relevant if claim.regeneration and claim not in direct]
        command = _unique(wrappers) or _unique(canonical)
        return SourceMapping(sources, confidence, command)

    def _convention(self, file: str, family: str | None) -> tuple[str, ...]:
        if family in {PROTOBUF, GRPC}:
            stem = proto_stem(file, family)
            return matching_source(file, stem, self.manifests.proto_paths) if stem else ()
        if family == THRIFT:
            stem = thrift_stem(file) or PurePosixPath(file).stem
            return matching_source(file, stem, self.manifests.thrift_paths)
        if family == GRAPHQL:
            stem = _GRAPHQL_OUTPUT.sub("", PurePosixPath(file).stem)
            candidates = [name for name in self.graphql_inputs if PurePosixPath(name).stem == stem]
            if candidates:
                return self._nearest(file, candidates)
        return self._nearest(file, self.schemas.get(family, []))

    @staticmethod
    def _nearest(file: str, candidates: list[str]) -> tuple[str, ...]:
        for parent in PurePosixPath(file).parents:
            nearby = [name for name in candidates if name != file and _under(name, parent.as_posix())]
            if nearby:
                return tuple(nearby) if len(nearby) == 1 else ()
        return ()
