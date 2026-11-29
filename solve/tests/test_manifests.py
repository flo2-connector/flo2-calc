"""flo2-calc-solve's plugin in both formats (the standard every MCP server here meets), naming the same server."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from flo2_calc_solve import __version__

HERE = Path(__file__).resolve().parents[1]


def load(path: str) -> dict:
    return json.loads((HERE / path).read_text())


def test_both_plugin_formats_name_the_same_server_command_and_arguments():
    agent, claude = load("mcp.json")["mcpServers"], load(".mcp.json")["mcpServers"]
    assert set(agent) == set(claude) == {"flo2-calc-solve"}
    a, c = agent["flo2-calc-solve"], claude["flo2-calc-solve"]
    assert a["type"] == "stdio" and "type" not in c
    assert (a["command"], a["args"]) == (c["command"], c["args"])
    assert a["args"][-1] == "flo2-calc-solve"
    assert "$schema" in load("mcp.json") and "$schema" not in load(".mcp.json")


def test_every_manifest_carries_the_package_version():
    pyproject = tomllib.loads((HERE / "pyproject.toml").read_text())["project"]
    assert pyproject["version"] == __version__
    for path in ("plugin.json", ".claude-plugin/plugin.json"):
        m = load(path)
        assert m["name"] == "flo2-calc-solve" and m["version"] == __version__, path
    assert "$schema" in load("plugin.json") and "$schema" not in load(".claude-plugin/plugin.json")


def test_every_dependency_is_pinned_exactly():
    deps = tomllib.loads((HERE / "pyproject.toml").read_text())["project"]["dependencies"]
    assert deps and all("==" in d for d in deps), deps
