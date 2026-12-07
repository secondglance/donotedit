import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.PIPE)


def _write(repo: Path, path: str, content: bytes) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)


@pytest.fixture
def mcp_repo(tmp_path):
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.name", "MCP Fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.test")
    _git(tmp_path, "config", "core.autocrlf", "false")
    _write(tmp_path, ".donotedit.toml", (
        b'[generators.example]\nartifacts = ["generated/client.py"]\n'
        b'sources = ["schema/input.txt"]\ncommand = ["python", "generate.py"]\n'
    ))
    _write(tmp_path, "schema/input.txt", b"input\n")
    _write(tmp_path, "generated/client.py", b"client = 1\n")
    _write(tmp_path, "manual.py", b"manual = 1\n")
    _write(tmp_path, "legacy.py", b"# @generated\nlegacy = 1\n")
    for index in range(5):
        _write(tmp_path, f"extra/{index}.py", b"# @generated\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "commit.gpgsign=false", "commit", "-m", "Fixture")
    return tmp_path


async def _call(session, name: str, arguments: dict, *, error: bool = False) -> dict:
    result = await session.call_tool(name, arguments)
    assert result.isError is error
    payload = result.structuredContent
    assert payload == json.loads(result.content[0].text)
    assert len(result.content[0].text) < 3000
    return payload


def test_stdio_tools_use_existing_detectors_without_modifying_the_repository(mcp_repo):
    repo = mcp_repo
    legacy = repo / "legacy.py"
    legacy.write_bytes(b"legacy = 2\n")
    diff = _git(repo, "diff", "--", "legacy.py").decode("utf-8")
    _write(repo, "manual.py", b"manual = 2\n")
    _git(repo, "add", "manual.py")
    before = _git(repo, "status", "--porcelain")
    before_index = (repo / ".git/index").read_bytes()
    objects = repo / ".git/objects"
    before_objects = set(objects.glob("**/*"))

    new_generated = (
        "diff --git a/new.py b/new.py\nnew file mode 100644\n"
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,2 @@\n+# @generated\n+value = 1\n"
    )

    async def test():
        temp = str(repo.parent)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "donotedit", "serve", "--repo", str(repo)],
            env={**os.environ, "TEMP": temp, "TMP": temp, "TMPDIR": temp},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == {"scan", "check", "explain"}
            assert all(tool.annotations.readOnlyHint for tool in tools)

            scan = await _call(session, "scan", {})
            assert scan["artifact_count"] == 6
            assert len(scan["findings"]) == scan["next_offset"] == 5
            page = await _call(session, "scan", {"offset": scan["next_offset"]})
            assert [item["path"] for item in page["findings"]] == ["generated/client.py"]
            assert page["next_offset"] is None

            explanation = await _call(session, "explain", {"path": "generated/client.py"})
            assert explanation["generated"]
            assert explanation["sources"] == ["schema/input.txt"]
            assert explanation["regeneration_command"] == "python generate.py"
            assert not (await _call(session, "explain", {"path": "manual.py"}))["generated"]
            await _call(session, "explain", {"path": "../outside.txt"}, error=True)

            listed = await _call(session, "check", {"paths": ["generated/client.py", "legacy.py", "manual.py"]})
            assert listed["status"] == "blocked"
            assert [item["path"] for item in listed["findings"]] == ["generated/client.py", "legacy.py"]
            assert listed["findings"][1]["detected_in"] == ["before"]
            assert (await _call(session, "check", {"paths": ["manual.py"]}))["status"] == "pass"
            await _call(session, "check", {"paths": [], "diff": ""}, error=True)
            await _call(session, "check", {"diff": "not a Git patch"}, error=True)
            large = await _call(session, "check", {"diff": "x" * (1024 * 1024 + 1)}, error=True)
            assert large == {"status": "error", "message": "Git diffs must be at most 1 MiB."}

            for patch, path, side in [(diff, "legacy.py", "before"), (new_generated, "new.py", "after")]:
                checked = await _call(session, "check", {"diff": patch})
                assert checked["status"] == "blocked"
                finding, = checked["findings"]
                assert finding["path"] == path
                assert finding["detected_in"] == [side]

    asyncio.run(asyncio.wait_for(test(), timeout=40))
    assert _git(repo, "status", "--porcelain") == before
    assert (repo / ".git/index").read_bytes() == before_index
    assert set(objects.glob("**/*")) == before_objects
