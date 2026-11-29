"""Shared helpers: graph builders, the command that starts flo2-calc-solve, and an MCP client session.

FLO2_CALC_SOLVE_SERVER, when set, is the command line to start instead of the installed `flo2-calc-solve` (CI's
image job sets it to a `docker run` of the image, confined as flo2's sandbox confines a helper), so the image answers
the same questions as the package.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def inp(nid: str, value: Any, source: Any = "given in the test") -> dict[str, Any]:
    return {"id": nid, "value": value, "source": source}


def op(nid: str, name: str, *args: str, **more: Any) -> dict[str, Any]:
    return {"id": nid, "op": name, "args": list(args), **more}


def target(relation: str, value: str, source: str = "the requirement") -> dict[str, Any]:
    return {"relation": relation, "value": value, "source": source}


# Heat through a wall: load = A * dT / R (steady state), the design variable its R-value.
WALL = {
    "nodes": [
        inp("A", "1200 ft^2", "the plan"),
        inp("dT", "70 delta_degF", "design temperatures"),
        inp("R", "13 ft^2*delta_degF*h/Btu", "the wall as drawn"),
        op("UA", "div", "A", "R"),
        op("load", "mul", "UA", "dT"),
    ],
    "result": "load",
}

# A square's side from its area: two roots, one of them negative.
SQUARE = {"nodes": [inp("s", "1 m"), op("area", "mul", "s", "s")], "result": "area"}

# How deep the dig can go and stay a clearance above groundwater.
DIG = {
    "nodes": [inp("depth", "1 ft"), inp("clearance", "2 ft", "the geotechnical report"), op("reach", "add", "depth", "clearance")],
    "result": "reach",
}

# Midspan deflection of a simply supported beam under a uniform load, 5 w L^4 / (384 E I); its constants are the
# test's own (an empirical or a standard's formula's constants come from the person or a document, never memory).
BEAM = {
    "nodes": [
        inp("five", "5"), inp("k", "384"), inp("w", "2 kN/m"), inp("E", "200 GPa"), inp("I", "80000000 mm^4"),
        inp("L", "1 m"), inp("four", "4"),
        op("L4", "pow", "L", "four"), op("num", "mul", "five", "w", "L4"), op("den", "mul", "k", "E", "I"),
        op("d", "div", "num", "den"),
    ],
    "result": "d",
}


def installed_command() -> str:
    beside = Path(sys.executable).parent / "flo2-calc-solve"
    if beside.exists():
        return str(beside)
    found = shutil.which("flo2-calc-solve")
    if found is None:
        pytest.fail("the flo2-calc-solve command is not installed: pip install . './solve[test]' first")
    return found


def calc_command() -> str:
    beside = Path(sys.executable).parent / "flo2-calc"
    return str(beside) if beside.exists() else (shutil.which("flo2-calc") or "flo2-calc")


def server_command(*extra: str) -> list[str]:
    override = shlex.split(os.environ.get("FLO2_CALC_SOLVE_SERVER", ""))
    return [*(override or [installed_command()]), *extra]


def under_image() -> bool:
    return bool(os.environ.get("FLO2_CALC_SOLVE_SERVER"))


@asynccontextmanager
async def session(command: list[str] | None = None, env: dict[str, str] | None = None) -> AsyncIterator[ClientSession]:
    command = command or server_command()
    params = StdioServerParameters(command=command[0], args=command[1:], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        yield s


def text_of(result: Any) -> str:
    return "".join(getattr(b, "text", "") for b in result.content if getattr(b, "type", None) == "text")


def answer_of(result: Any) -> dict[str, Any]:
    assert not result.is_error, text_of(result)
    return json.loads(result.content[0].text)
