"""flo2-calc-solve over a real MCP client session: flo2's helper contract, the one tool, and its record re-run by
flo2-calc itself.

Under CI's image job (FLO2_CALC_SOLVE_SERVER set) these ask the image, confined as flo2's sandbox confines a helper.
"""

from __future__ import annotations

import json
import subprocess

import anyio
import pytest
from conftest import SQUARE, WALL, answer_of, calc_command, server_command, session, target, text_of, under_image

from flo2_calc_solve import __version__
from flo2_calc_solve.server import READ_ONLY, TOOLS


def run(coro):
    return anyio.run(coro)


def test_version_answers_without_starting_a_server():
    out = subprocess.run([*server_command(), "--version"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == f"flo2-calc-solve {__version__}"


def test_tools_list_is_the_one_tool_with_its_class():
    async def go():
        async with session() as s:
            return (await s.list_tools()).tools, s

    tools, _ = run(go)
    assert tuple(t.name for t in tools) == TOOLS == ("solve_for_variable",)
    t = tools[0]
    assert t.annotations.read_only_hint is READ_ONLY["solve_for_variable"] is False
    assert t.annotations.destructive_hint is False and t.annotations.open_world_hint is False
    assert set(t.input_schema["required"]) == {"formula", "variable", "target", "name"}
    assert set(t.input_schema["properties"]) == {"formula", "variable", "target", "name", "assumptions", "unit", "supports"}


def test_a_solve_over_mcp_returns_the_value_and_its_record_as_a_file():
    async def go():
        async with session() as s:
            return await s.call_tool("solve_for_variable", {
                "formula": WALL, "variable": "R", "target": target("le", "6000 Btu/h"), "name": "wall-r-range",
                "assumptions": [{"bound": "gt", "value": "0"}, {"stated": "steady state; no solar gain"}],
            })

    result = run(go)
    answer = answer_of(result)
    assert answer["status"] == "ok" and answer["range"]["reads"] == "R >= 14 ft^2*delta_degF*h/Btu"
    resource = result.content[1].resource
    assert str(resource.uri) == "calcfile:///wall-r-range.calc.json" and resource.mime_type == "application/json"
    rec = json.loads(resource.text)
    assert rec["record_format"] == "flo2-calc computation record" and rec["status"] == "computed"
    assert answer["record"]["content_hash"] == rec["content_hash"]


def test_its_record_is_re_run_by_flo2_calc_with_no_sympy():
    async def solve():
        async with session() as s:
            return await s.call_tool("solve_for_variable", {
                "formula": WALL, "variable": "R", "target": target("eq", "6000 Btu/h"), "name": "wall-r-value",
                "assumptions": [{"bound": "gt", "value": "0"}],
            })

    rec = json.loads(run(solve).content[1].resource.text)

    async def rerun():
        async with session([calc_command()]) as s:
            return await s.call_tool("rerun_record", {"record": rec})

    again = answer_of(run(rerun))
    assert again["status"] == "ok" and again["reproduces"] is True


def test_no_solution_and_more_than_one_are_normal_replies_with_no_file():
    async def go():
        async with session() as s:
            none = await s.call_tool("solve_for_variable", {"formula": SQUARE, "variable": "s", "target": target("eq", "-9 m^2"), "name": "x"})
            two = await s.call_tool("solve_for_variable", {"formula": SQUARE, "variable": "s", "target": target("eq", "9 m^2"), "name": "x"})
            return none, two

    none, two = run(go)
    for result, kind in ((none, "no_solution"), (two, "more_than_one_solution")):
        assert not result.is_error and len(result.content) == 1
        assert answer_of(result)["refused"]["kind"] == kind


def test_a_malformed_call_is_an_error_naming_the_field():
    async def go():
        async with session() as s:
            return await s.call_tool("solve_for_variable", {
                "formula": WALL, "variable": "R", "target": {"value": "6000 Btu/h", "source": "x"}, "name": "x"})

    result = run(go)
    assert result.is_error and "Malformed call. target.relation:" in text_of(result)


@pytest.mark.skipif(under_image(), reason="the image's deadline is its own ENV (flo2.io's 20 s), not this process's")
@pytest.mark.parametrize("deadline", ["1"])
def test_the_server_answers_again_after_a_solve_is_stopped_at_its_deadline(deadline):
    # A general quartic in symbols is far past a second of SymPy; the next call is answered at once.
    nodes = [{"id": "x", "value": "1", "source": "t"}] + [{"id": c, "value": v, "source": "t"} for c, v in (("a", "2"), ("b", "3"), ("c", "5"), ("four", "4"), ("three", "3"))]
    nodes += [{"id": "x4", "op": "pow", "args": ["x", "four"]}, {"id": "x3", "op": "pow", "args": ["x", "three"]},
              {"id": "ax3", "op": "mul", "args": ["a", "x3"]}, {"id": "bx", "op": "mul", "args": ["b", "x"]},
              {"id": "cx2", "op": "mul", "args": ["c", "x", "x"]}, {"id": "f", "op": "add", "args": ["x4", "ax3", "cx2", "bx"]}]

    async def go():
        import os

        env = {**os.environ, "FLO2_CALC_DEADLINE": deadline}
        async with session(env=env) as s:
            stopped = await s.call_tool("solve_for_variable", {"formula": {"nodes": nodes, "result": "f"}, "variable": "x",
                                                               "target": target("eq", "7"), "name": "q"})
            after = await s.call_tool("solve_for_variable", {"formula": SQUARE, "variable": "s", "target": target("eq", "9 m^2"),
                                                             "name": "side", "assumptions": [{"bound": "gt", "value": "0"}]})
            return stopped, after

    stopped, after = run(go)
    a = answer_of(stopped)
    assert a["refused"]["kind"] == "exceeds_limits" and a["refused"]["limit"]["name"] == "deadline"
    assert answer_of(after)["solution"]["value"] == "3 m"
