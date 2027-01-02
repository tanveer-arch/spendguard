"""Packaging and published uvx entry-point regressions."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib


ROOT = Path(__file__).resolve().parents[1]
UVX_COMMAND = 'uvx --from spendguard-mcp --with "mcp<2" spendguard'
UVX_ARGS = ["--from", "spendguard-mcp", "--with", "mcp<2", "spendguard"]


def test_distribution_declares_the_spendguard_console_script():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]

    assert project["name"] == "spendguard-mcp"
    assert project["scripts"]["spendguard"] == "spendguard.cli:main"


def test_mcp_dependency_excludes_sdk_two():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]

    assert "mcp>=1.0.0,<2" in project["dependencies"]


def test_published_uvx_command_is_documented_consistently():
    for relative_path in ("README.md", "docs/SETUP.md", "SKILL.md"):
        contents = (ROOT / relative_path).read_text(encoding="utf-8")
        assert UVX_COMMAND in contents, relative_path
        assert "uvx spendguard-mcp" not in contents, relative_path


def test_example_client_config_uses_distribution_and_executable_names():
    config = json.loads(
        (ROOT / "examples/.mcp.json.example").read_text(encoding="utf-8")
    )

    server = config["mcpServers"]["spendguard"]
    assert server["command"] == "uvx"
    assert server["args"] == UVX_ARGS


def test_console_script_initializes_and_lists_mcp_tools(tmp_path):
    executable = shutil.which("spendguard")
    assert executable, "Install the project with pip install -e '.[dev]' first"

    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "spendguard-packaging-test", "version": "1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        },
    ]
    request = "".join(json.dumps(message) + "\n" for message in messages)
    environment = {
        **os.environ,
        "SPENDGUARD_HOME": str(tmp_path / "spendguard-home"),
    }

    completed = subprocess.run(
        [executable],
        input=request,
        capture_output=True,
        text=True,
        timeout=20,
        cwd=tmp_path,
        env=environment,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr

    responses = []
    for line in completed.stdout.splitlines():
        try:
            responses.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    by_id = {message.get("id"): message for message in responses if "id" in message}
    assert "result" in by_id[1], completed.stdout + completed.stderr
    assert by_id[1]["result"]["serverInfo"]["name"] == "spendguard"
    assert "result" in by_id[2], completed.stdout + completed.stderr

    tool_names = {tool["name"] for tool in by_id[2]["result"]["tools"]}
    assert {
        "describe_engine_capabilities",
        "estimate_query_cost",
        "run_query_bounded",
        "spend_report",
        "set_budget",
        "suggest_cheaper_query",
    } <= tool_names
