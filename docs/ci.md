# DoNotEdit in CI

## Guard pull requests

Pin a DoNotEdit commit in a workflow on the base repository. This job reads
the PR's Git objects and posts one comment with the result. Keep the job
dedicated to the guard so it never checks out or runs contributor code.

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

Make `generated-files` a required status check to enforce it at merge. A
maintainer can apply the `donotedit:allow` PR label for intentional changes.
The comment and log record the override. The `donotedit:allow` commit trailer
applies to the local commit hook.

## Verify freshness in CI

Run freshness verification in a separate `pull_request` workflow with
read-only permissions. Prepare a trusted Linux Docker image containing the
generator and dependencies before the verification step. This example uses
the official Alpine Python image for a Python-only generator.

```yaml
name: Generated file freshness
on: pull_request
permissions:
  contents: read
jobs:
  generated-freshness:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          persist-credentials: false
      - run: docker pull python:3.12-alpine
      - uses: secondglance/donotedit/verify@YOUR_PINNED_COMMIT_SHA
        with:
          image: python:3.12-alpine
```

The verification job fails when at least one artifact is stale and reports
a reason for each skip. Check the counts when introducing this job so you know
which artifacts the selected image can verify.
