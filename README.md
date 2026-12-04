# DoNotEdit

Code generators produce files that developers and AI agents sometimes edit by
hand because the generated file is already open in the editor. This can happen
with protobuf and gRPC stubs, OpenAPI and GraphQL clients, Prisma output, SDKs,
and ORM models. The edit works until the next regeneration silently overwrites
it. The bug can then return in production with no record of why the fix vanished.

DoNotEdit runs locally or in your CI and makes no LLM calls. Phase 0 provides the
package scaffold and CLI help.

## Install

This PyPI install command is a placeholder.

```sh
pip install donotedit
```

Use an editable install to try the Phase 0 scaffold from a checkout.

```sh
python -m pip install -e ".[test]"
donotedit --help
python -m pytest
```

## Configuration design

The optional `.donotedit.toml` file lives at the repository root. This format is
a Phase 0 draft. Configuration will only override discovery or add custom
generators. With no file or an empty file, built-in discovery will apply.

```toml
[discovery]
include = ["legacy/generated/*.py"]
exclude = ["legacy/generated/manual.py"]

[generators.catalog]
artifacts = ["client/generated/*.py"]
sources = ["schema/catalog.yaml"]
command = ["python", "scripts/generate_catalog.py"]
```

All paths and glob patterns are relative to the repository root and use
forward slashes. `include` declares additional generated files. `exclude`
takes precedence over includes, built-in discovery, and custom generator
artifact matches. Omitted lists are empty.

Each `[generators.<name>]` table names one custom generator and requires an
`artifacts` list. The optional `sources` list identifies its inputs, and the
optional `command` array lists the executable followed by its arguments for
regeneration from the repository root. Discovery uses the artifact patterns
and reads the other fields as metadata. Phase 0 does not load this file.
