import subprocess
import sys
import sysconfig
from pathlib import Path


def test_cli_help() -> None:
    executable = "donotedit.exe" if sys.platform == "win32" else "donotedit"
    console_script = Path(sysconfig.get_path("scripts")) / executable

    result = subprocess.run(
        [str(console_script), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "usage: donotedit" in result.stdout
    assert "Guard generated files against hand edits." in result.stdout
