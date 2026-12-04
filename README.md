# DoNotEdit

Code generators produce files that developers and AI agents sometimes edit by
hand because the generated file is already open in the editor. This can happen
with protobuf and gRPC stubs, OpenAPI and GraphQL clients, Prisma output, SDKs,
and ORM models. The edit works until the next regeneration silently overwrites
it. The bug can then return in production with no record of why the fix vanished.

DoNotEdit runs locally or in your CI and makes no LLM calls.

## Install

This PyPI install command is a placeholder.

```sh
pip install donotedit
```

Use an editable install to try DoNotEdit from a checkout.

```sh
python -m pip install -e ".[test]"
donotedit --help
python -m pytest
```

## Discover generated files

With Git installed, run `donotedit scan` from any directory inside a Git working tree. To scan a
different checkout, run `donotedit scan /path/to/repo`. The inventory lists each
artifact, the evidence for finding it, its generator, and its source inputs.
A dash means the scanner could not identify the generator or inputs.

The scan considers tracked files and unignored new files in the working tree.
It uses generated-code headers, Git's `linguist-generated` attribute, and local
generator manifests for protobuf and Buf, gRPC, OpenAPI Generator, GraphQL Code
Generator, Prisma, and Thrift. It reads configuration as data, including
GraphQL JS or TS configs with a static object. The scanner does not resolve
remote inputs or run generator commands.

## Configuration

The optional `.donotedit.toml` file lives at the repository root. Configuration
only overrides discovery or adds custom generators. With no file or an empty
file, built-in discovery applies.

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
forward slashes. `*` stays within one path segment and `**` can span directories.
`include` declares additional generated files. `exclude`
takes precedence over includes, built-in discovery, and custom generator
artifact matches. Omitted lists are empty.

Each `[generators.<name>]` table names one custom generator and requires an
`artifacts` list. The optional `sources` list identifies its inputs, and the
optional `command` array lists the executable followed by its arguments for
regeneration from the repository root. Discovery uses the artifact patterns
and lists any matching source inputs.
