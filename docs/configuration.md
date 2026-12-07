# DoNotEdit configuration

The optional UTF-8 `.donotedit.toml` file lives at the Git repository root.
An absent or empty file uses built-in discovery. The file accepts two top-level
tables, `discovery` and `generators`. Unknown keys are configuration errors.

## Discovery overrides

```toml
[discovery]
include = ["legacy/generated/**"]
exclude = ["legacy/generated/manual.py"]
```

| Key | Type | Effect |
| --- | --- | --- |
| `include` | Array of path patterns | Marks matching files as generated. |
| `exclude` | Array of path patterns | Takes precedence over includes, built-in detection, Git attributes, and custom generators. |

Use paths relative to the repository root and forward slashes. An exact path
matches one file. `*`, `?`, and character classes match within one path
segment. A `**` segment matches zero or more directories. Omitted lists default
to empty. For a headerless file that only needs protection, a
`linguist-generated` entry in `.gitattributes` also works.

## Custom generators

Use a named table when you know which command produces an output.

```toml
[generators.catalog]
artifacts = ["client/generated/*.py"]
sources = ["schema/catalog.yaml"]
command = ["python", "scripts/generate_catalog.py"]
```

| Key | Type | Effect |
| --- | --- | --- |
| `artifacts` | Required, nonempty array of path patterns | Declares the generator's outputs. |
| `sources` | Optional array of path patterns | Lists matching repository files as source inputs. |
| `command` | Optional array of strings | Sets the executable and arguments, run from the repository root. |

Use a different table for each set of outputs with a different command.
Keep artifact patterns disjoint so each generated file has one owner. A command
is metadata in `scan --explain` and MCP `explain`. Only an explicit `verify`
can run it, and that requires a compatible offline Docker image.

Run `donotedit scan --explain` from the checkout to confirm that the expected
files, sources, and command appear before enabling a guard.
