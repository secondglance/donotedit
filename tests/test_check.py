import json
import subprocess
import sys

import pytest

from donotedit.check import check


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "--quiet")
    git("config", "user.name", "DoNotEdit Tests")
    git("config", "user.email", "tests@example.invalid")
    (tmp_path / "sdk.py").write_text("# DO NOT EDIT\n", encoding="utf-8")
    (tmp_path / "manual.py").write_text("value = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "Initial")
    return tmp_path, git


def test_staged_check_uses_index_and_looks_for_removed_headers(repo):
    root, git = repo
    (root / "sdk.py").write_text("edited = True\n", encoding="utf-8")
    git("add", "sdk.py")
    (root / "sdk.py").write_text("# DO NOT EDIT\n", encoding="utf-8")
    (root / "another.py").write_text("# DO NOT EDIT\n", encoding="utf-8")

    result = check(root, None, None, [])

    assert result.status == "blocked"
    finding, = result.findings
    assert finding.path == "sdk.py"
    assert finding.detected_in == ("before",)
    assert finding.artifact.guidance() == "Source not identified."


def test_clean_staged_changes_pass(repo):
    root, git = repo
    (root / "manual.py").write_text("value = 2\n", encoding="utf-8")
    git("add", "manual.py")
    assert check(root, None, None, []).status == "pass"


def test_cached_git_attributes_come_from_staged_snapshot(repo):
    root, git = repo
    (root / ".gitattributes").write_text("manual.py linguist-generated\n", encoding="utf-8")
    (root / "manual.py").write_text("value = 2\n", encoding="utf-8")
    git("add", ".gitattributes", "manual.py")
    (root / ".gitattributes").write_text("manual.py -linguist-generated\n", encoding="utf-8")

    result = check(root, None, None, [])

    finding, = result.findings
    assert finding.path == "manual.py"
    assert finding.detected_in == ("after",)
    assert finding.artifact.evidence == ("linguist-generated attribute",)


def test_range_uses_tree_attributes_and_honors_pr_label(repo):
    root, git = repo
    (root / ".gitattributes").write_text("manual.py linguist-generated\n", encoding="utf-8")
    git("add", ".gitattributes")
    git("commit", "-qm", "Declare generated file")
    (root / "manual.py").write_text("value = 2\n", encoding="utf-8")
    git("add", "manual.py")
    git("commit", "-qm", "Change generated file")
    (root / ".gitattributes").unlink()
    git("add", ".gitattributes")

    blocked = check(root, "HEAD^...HEAD", None, [])
    allowed = check(root, "HEAD^...HEAD", None, ["donotedit:allow"])

    assert blocked.status == "blocked"
    assert allowed.status == "allowed"
    assert blocked.findings == allowed.findings
    assert allowed.findings[0].path == "manual.py"
    assert allowed.as_json()["override"] == {"kind": "pr-label", "value": "donotedit:allow"}


def test_three_dot_range_ignores_base_branch_only_changes(repo):
    root, git = repo
    git("branch", "feature")
    (root / "sdk.py").write_text("# DO NOT EDIT\nbase_only = True\n", encoding="utf-8")
    git("add", "sdk.py")
    git("commit", "-qm", "Advance base")
    git("branch", "base")
    git("checkout", "-q", "feature")
    (root / "manual.py").write_text("value = 3\n", encoding="utf-8")
    git("add", "manual.py")
    git("commit", "-qm", "Edit manual code")

    assert check(root, "base..feature", None, []).status == "blocked"
    assert check(root, "base...feature", None, []).status == "pass"


def test_only_commit_trailer_is_an_override(repo):
    root, git = repo
    (root / "sdk.py").write_text("# DO NOT EDIT\nvalue = 2\n", encoding="utf-8")
    git("add", "sdk.py")
    message = root / "message"
    message.write_text("Please use donotedit:allow if needed.\n", encoding="utf-8")
    assert check(root, None, message, []).status == "blocked"

    message.write_text("Regenerate the SDK\n\ndonotedit:allow\n", encoding="utf-8")
    allowed = check(root, None, message, [])
    assert allowed.status == "allowed"
    assert allowed.as_json()["override"] == {"kind": "commit-trailer", "value": "donotedit:allow"}


def test_rename_and_delete_keep_the_previous_classification(repo):
    root, git = repo
    git("mv", "sdk.py", "renamed.py")
    original, = check(root, None, None, []).as_json()["findings"]
    assert (original["change"], original["path"], original["previous_path"]) == ("R", "renamed.py", "sdk.py")

    git("reset", "--hard", "HEAD")
    git("rm", "sdk.py")
    deleted, = check(root, None, None, []).as_json()["findings"]
    assert (deleted["change"], deleted["path"], deleted["detected_in"]) == ("D", "sdk.py", ["before"])


def test_staged_exclusion_cannot_erase_previous_generated_evidence(repo):
    root, git = repo
    (root / ".donotedit.toml").write_text('[discovery]\nexclude = ["sdk.py"]\n', encoding="utf-8")
    (root / "sdk.py").write_text("value = 2\n", encoding="utf-8")
    git("add", ".donotedit.toml", "sdk.py")
    assert check(root, None, None, []).status == "blocked"


def test_first_commit_and_json_status(tmp_path):
    subprocess.run(["git", "-C", str(tmp_path), "init", "--quiet"], check=True)
    (tmp_path / "sdk.py").write_text("# DO NOT EDIT\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "sdk.py"], check=True)
    result = subprocess.run(
        [sys.executable, "-m", "donotedit", "check", "--json"], cwd=tmp_path,
        capture_output=True, text=True,
    )
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["schema_version"] == 1
    assert report["status"] == "blocked"
    assert report["findings"][0]["change"] == "A"


def test_bad_json_range_has_distinct_error_exit(repo):
    root, _ = repo
    result = subprocess.run(
        [sys.executable, "-m", "donotedit", "check", "--json", "HEAD"], cwd=root,
        capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["status"] == "error"
