# DoNotEdit

[![CI](https://github.com/secondglance/donotedit/actions/workflows/ci.yml/badge.svg)](https://github.com/secondglance/donotedit/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)[![PyPI](https://img.shields.io/pypi/v/donotedit.svg)](https://pypi.org/project/donotedit/)
[![Verified by M8ven](https://m8ven.ai/badge/mcp/secondglance-donotedit-pkv7dx)](https://m8ven.ai/verified?check=https%3A%2F%2Fgithub.com%2Fsecondglance%2Fdonotedit)

![A Git commit is blocked after a direct edit to a generated protobuf file. DoNotEdit points to the source and regeneration command.](docs/demo.gif)

A developer or coding agent can make a fix in a generated file, only to lose it
the next time the generator runs. DoNotEdit flags the edit before it lands and
points to the source and regeneration command when it can identify them. It
works with generated protobuf and gRPC stubs, OpenAPI and GraphQL clients,
Prisma output, and other files with generation markers.

Each check runs on your machine or in your own CI. DoNotEdit makes no LLM calls.

## Install

Requires Python 3.10 or newer.

```sh
pip install donotedit
```

Use an editable install to try DoNotEdit from a checkout.

```sh
python -m pip install -e ".[test]"
donotedit --help
python -m pytest
```

Add the MCP extra from the same checkout to use DoNotEdit in a coding agent.

```sh
python -m pip install -e ".[mcp]"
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

For a committed generated output with no header or recognized manifest, add
its path to the repository's `.gitattributes`. For example, to mark a
confirmed generated directory:

```gitattributes
client/generated/** linguist-generated
```

This gives DoNotEdit evidence for detection and edit guarding. If you also
know its source files and regeneration command, declare a
[custom generator](docs/configuration.md#custom-generators).

Exit code 0 means the scan completed. Exit code 2 means the repository could not be read.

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
changed paths and the discovery data it needs.

Exit code `0` means the check passed or an override was used. `1` means generated
files changed and the check blocked them. `2` means the check could not run.

Use `--repo` to give a path inside a Git worktree to check. Use `--commit-message` to give the commit message file supplied by the commit-msg hook. Use `--pr-label` to give a pull request label; it may be repeated.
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

Use the [pull request workflow](docs/ci.md#guard-pull-requests) to run the same
guard during review and post one comment with the paths and how to regenerate.

## Verify generated files are current

```sh
donotedit verify --image my-generator:local
```

Use `--repo` to give a path inside a Git worktree to verify.

`verify` reads the committed `HEAD` snapshot. For each known regeneration
command, it removes that command's committed outputs from a temporary
workspace, runs the command, and compares the regenerated bytes with the
commit. The checkout and index stay untouched. Commit a source change before
verifying it.

Use a trusted local Linux Docker image that contains `/bin/sh`, `tar`, and the
generator and its dependencies. The image must have no declared volumes, and
the generator must run as an unprivileged user. The container has no network,
a read-only root filesystem, and temporary storage for its workspace and
`/tmp`. It receives regular committed files without Git metadata, symlinks,
or submodules. DoNotEdit never pulls an image.

The output reports each artifact as `current`, `stale`, or `skipped`. A
successful generator that fails to recreate an output also makes it stale.
Unknown commands, missing tools, and commands that fail in the sandbox are
skipped with a reason. Exit code `1` means at least one artifact is stale,
`0` means no stale artifact was found, including runs with skips, and `2`
means verification could not read the repository.

The [optional freshness workflow](docs/ci.md#verify-freshness-in-ci) runs
`verify` on a GitHub Actions runner.

## Use with an MCP client

Launch the stdio server with `donotedit serve --repo /path/to/repo`. The
server stays bound to the Git checkout selected at launch. In Codex, register
it with the CLI.

```sh
codex mcp add donotedit -- donotedit serve --repo /path/to/repo
```

For clients using an `mcpServers` configuration, use the executable from
the environment where you installed the MCP extra. Use an absolute executable
path if the client cannot find `donotedit` on its PATH.

```json
{
  "mcpServers": {
    "donotedit": {
      "command": "donotedit",
      "args": ["serve", "--repo", "/path/to/repo"]
    }
  }
}
```

| Tool | Input | What it returns |
| --- | --- | --- |
| `scan` | Optional `offset` | Counts and up to five generated artifacts |
| `check` | `paths` or a unified Git `diff`, plus optional `offset` | A pass or blocked verdict and up to five findings |
| `explain` | One `path`, plus optional `source_offset` | Generated status, evidence, source paths, and the regeneration command when known |

Use paths relative to the repository root with forward slashes. A file-list
check consults the working tree and committed `HEAD`. A diff check applies the
patch to committed `HEAD` in a temporary Git index and object store. The tools
leave the checkout untouched and return summaries without file contents or
raw diffs. A check accepts up to 500 paths or a diff up to 1 MiB. Use the
returned `next_offset` or `next_source_offset` to request another page.

## Configuration

DoNotEdit works without configuration. Use the
[configuration reference](docs/configuration.md) to override discovery or map
custom generated outputs to their sources and commands.


Create a `.donotedit.toml` file in the repository root:

```toml
[discovery]
include = ["legacy/generated/**"]
exclude = ["legacy/generated/manual.py"]
```

## License

This project is MIT licensed. See the [LICENSE](LICENSE) file for details.


## Related projects

- [FourEyes](https://github.com/secondglance/foureyes) shows who gains or loses CODEOWNERS review authority in a change.
- [OffScript](https://github.com/secondglance/offscript) is a paired-patch corpus for evaluating pull request gates.
