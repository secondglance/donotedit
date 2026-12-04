"""Inspect only Git objects from a PR. No contributor checkout is created."""

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

_SHA = re.compile(r"[0-9a-f]{40}")


def inspect(directory: Path, event: dict, remote: str, token: str) -> dict:
    pull = event["pull_request"]
    number = pull["number"]
    base, head = pull["base"]["sha"], pull["head"]["sha"]
    if type(number) is not int or number <= 0 or not all(_SHA.fullmatch(sha) for sha in (base, head)):
        raise ValueError("Invalid pull request refs.")
    subprocess.run(["git", "init", "--quiet", str(directory)], check=True)
    # Git only sees the credential during this fetch. No credential is saved.
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    fetch_env = {**os.environ, "DONOTEDIT_GIT_HEADER": f"Authorization: Basic {auth}"}
    subprocess.run(
        ["git", "-C", str(directory), f"--config-env=http.{remote}.extraheader=DONOTEDIT_GIT_HEADER",
         "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
         remote, base, f"refs/pull/{number}/head"],
        env=fetch_env, check=True,
    )
    labels = [label["name"] for label in pull.get("labels", [])]
    args = [sys.executable, "-I", "-m", "donotedit", "check", "--json",
            "--repo", str(directory), f"{base}...{head}"]
    if "donotedit:allow" in labels:
        args += ["--pr-label", "donotedit:allow"]
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8")
    if result.returncode not in {0, 1}:
        raise RuntimeError(result.stdout.strip() or result.stderr.strip() or "DoNotEdit check failed.")
    return json.loads(result.stdout)


def main() -> None:
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request_target":
        raise SystemExit("DoNotEdit expects a pull_request_target event in a trusted workflow.")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    remote = f'{os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}.git'
    runner_temp = Path(os.environ["RUNNER_TEMP"])
    with TemporaryDirectory(prefix="donotedit-git-", dir=runner_temp) as directory:
        report = inspect(Path(directory), event, remote, os.environ.pop("DONOTEDIT_GITHUB_TOKEN"))
    with NamedTemporaryFile(mode="w", prefix="donotedit-report-", suffix=".json", dir=runner_temp,
                            encoding="utf-8", delete=False) as report_file:
        json.dump(report, report_file)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f'report={report_file.name}\nstatus={report["status"]}\n')
    print(f'DoNotEdit {report["status"]}. Generated files changed: {len(report["findings"])}.')
    if report["override"]:
        print(f'Override used ({report["override"]["kind"]}): {report["override"]["value"]}')
    for finding in report["findings"]:
        print(f'  {json.dumps(finding["path"])}: {json.dumps(finding["guidance"])}')


if __name__ == "__main__":
    main()
