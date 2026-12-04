import subprocess

import pytest

from donotedit.repository import Repository


@pytest.fixture
def fixture_repo(tmp_path):
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)

    def add_files(files):
        for name, content in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return Repository.open(tmp_path)

    return add_files
