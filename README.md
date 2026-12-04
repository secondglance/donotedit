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

Header markers are read from the leading comments, including a leading Python
docstring, within the first 80 lines and 64 KiB. Comments after the first code
line do not count as headers. Recognized Java generator annotations can also
be read within that window. Git attributes and manifests can identify files
independently of their headers.

## Find the source and regeneration command

```sh
donotedit scan --explain
```

This adds confidence and guidance to the inventory. For example, if a Buf
configuration ties an output to `api/user.proto`, the guidance reads
“This file is generated from api/user.proto. Edit that file and run: buf generate.”
If the command belongs in a subdirectory, the inventory shows where to run it.

- **Exact** means a generator config or a literal build recipe establishes
  the source.
- **Likely** means a header or a path convention suggests the source.
- **Unknown** means there is no supported local source or the evidence
  conflicts. The artifact stays in the inventory.

DoNotEdit reads supported generator configs, package scripts, and Makefile
targets to find a regeneration command. A source may be known even when the
command is unclear. Commands are guidance and are never run by `scan`.

## Guard generated files

```sh
donotedit check
donotedit check main...HEAD --json
```

`check` needs Git 2.43 or later and uses the staged snapshot by default. A two-dot range compares two
commits directly. A three-dot range compares the merge base with the head,
as a pull request does. The guard classifies changed paths on both sides, so
removing a marker, renaming a generated file, or deleting it still shows a
finding. It also checks newly added generated files. It reads Git blobs for
changed paths and the discovery data it needs. Regeneration verification
comes in Phase 4.

Exit code `0` means the check passed or an override was used. `1` means generated
files changed and the check blocked them. `2` means the check could not run.
`--json` reports the status, findings, evidence, source guidance, and any
override in a versioned object.

### Pre-commit hook

Pin a DoNotEdit commit in `.pre-commit-config.yaml`.

```yaml
repos:
  - repo: https://github.com/secondglance/donotedit
    rev: YOUR_PINNED_COMMIT_SHA
    hooks:
      - id: donotedit
```

Run `pre-commit install --hook-type commit-msg`. This stage can read the
message being committed. For intentional generated changes, put
`donotedit:allow` on its own line in the commit's trailer block, after a blank
line. The check records the override and lists the affected files.

### Pull request action

Pin the DoNotEdit action in a workflow on the base repository.

```yaml
name: DoNotEdit
on:
  pull_request_target:
    types: [opened, synchronize, reopened, edited, labeled, unlabeled]
permissions:
  contents: read
  pull-requests: write
concurrency:
  group: donotedit-${{ github.event.pull_request.number }}
  cancel-in-progress: true
jobs:
  generated-files:
    runs-on: ubuntu-latest
    steps:
      - uses: secondglance/donotedit@YOUR_PINNED_COMMIT_SHA
```

The action fetches the PR history as Git objects and uses the trusted,
pinned action to read it. Use a dedicated job without checking out or running
PR code. The action fails the check on a blocked edit and updates a single bot
comment with the affected files and source guidance. A maintainer can apply
the `donotedit:allow` PR label for intentional changes. The comment and log
record the override. The local commit trailer applies to the commit hook.
Make the `generated-files` job a required status check to enforce this at merge.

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
and lists any matching source inputs. The command appears in `scan --explain`
for the matching artifacts.
