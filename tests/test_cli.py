import subprocess
import sys
import sysconfig
from pathlib import Path


def _console_script() -> Path:
    executable = "donotedit.exe" if sys.platform == "win32" else "donotedit"
    return Path(sysconfig.get_path("scripts")) / executable


def test_cli_help() -> None:
    result = subprocess.run(
        [str(_console_script()), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "usage: donotedit" in result.stdout
    assert "Guard generated files against hand edits." in result.stdout


def test_scan_from_installed_entry_point(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / "sdk.py").write_text("# DO NOT EDIT\n", encoding="utf-8")

    result = subprocess.run(
        [str(_console_script()), "scan"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.splitlines() == [
        "Artifact | Evidence | Generator | Source inputs",
        "sdk.py | DO NOT EDIT header | - | -",
    ]

    explained = subprocess.check_output([str(_console_script()), "scan", "--explain"], cwd=tmp_path, text=True)
    assert explained.splitlines() == [
        "Artifact | Evidence | Generator | Source inputs | Confidence | Guidance",
        "sdk.py | DO NOT EDIT header | - | - | unknown | Source not identified.",
    ]
