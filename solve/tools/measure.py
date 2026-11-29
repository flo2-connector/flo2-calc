#!/usr/bin/env python3
"""Measure flo2-calc-solve's image's peak memory in flo2's sandbox shape, for the broker's cap.

    python3 solve/tools/measure.py [--image flo2-calc-solve:local] [--cap 256m]

Starts ONE container of the image under flo2-tool-sandbox's flags (no network, a read-only root, a 64 MB /tmp, user
65534, no capabilities, one CPU, 64 processes, the memory cap with no swap), drives a session of solves heavier than
a decision needs (every kind of answer: exact and rounded values, roots of compound units, ranges, no solution, more
than one, no closed form, a unit mismatch), then one rearrangement only the deadline stops (a general quartic in
symbols, which SymPy answers only with a Piecewise form, refused, after about 9 s; with --deadline 5 it is stopped at
the deadline instead), then reads the container's cgroup memory.peak before closing it. Prints one JSON line: the stopped call
must come back as a normal reply naming the deadline, and the container must still answer afterwards. Needs docker,
the image, the mcp client, and a cgroup v2 host that exposes memory.peak.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import uuid
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def inp(i: str, v: str) -> dict:
    return {"id": i, "value": v, "source": "measure.py"}


def op(i: str, o: str, *a: str) -> dict:
    return {"id": i, "op": o, "args": list(a)}


WALL = {"nodes": [inp("A", "1200 ft^2"), inp("dT", "70 delta_degF"), inp("R", "13 ft^2*delta_degF*h/Btu"),
                  op("UA", "div", "A", "R"), op("load", "mul", "UA", "dT")], "result": "load"}
SQUARE = {"nodes": [inp("s", "1 m"), op("area", "mul", "s", "s")], "result": "area"}
BEAM = {"nodes": [inp("five", "5"), inp("k", "384"), inp("w", "2 kN/m"), inp("E", "200 GPa"), inp("I", "80000000 mm^4"),
                  inp("L", "1 m"), inp("four", "4"), op("L4", "pow", "L", "four"), op("num", "mul", "five", "w", "L4"),
                  op("den", "mul", "k", "E", "I"), op("d", "div", "num", "den")], "result": "d"}
ROCKET = {"nodes": [inp("ve", "3000 m/s"), inp("m0", "500000 kg"), inp("mf", "1 kg"), op("ratio", "div", "m0", "mf"),
                    op("lr", "ln", "ratio"), op("dv", "mul", "ve", "lr")], "result": "dv"}
QUARTIC = {"nodes": [inp("x", "1"), inp("a", "2"), inp("b", "3"), inp("c", "5"), inp("four", "4"), inp("three", "3"),
                     op("x4", "pow", "x", "four"), op("x3", "pow", "x", "three"), op("ax3", "mul", "a", "x3"),
                     op("bx", "mul", "b", "x"), op("cx2", "mul", "c", "x", "x"), op("f", "add", "x4", "ax3", "cx2", "bx")],
           "result": "f"}
POSITIVE = [{"bound": "gt", "value": "0"}]


def t(rel: str, v: str) -> dict:
    return {"relation": rel, "value": v, "source": "measure.py"}


SOLVES = [
    ("wall_eq", WALL, "R", t("eq", "6000 Btu/h"), None, "ok"),
    ("wall_limit", WALL, "R", t("le", "6000 Btu/h"), POSITIVE, "ok"),
    ("square_positive", SQUARE, "s", t("eq", "2 m^2"), POSITIVE, "ok"),
    ("square_two", SQUARE, "s", t("eq", "9 m^2"), None, "more_than_one_solution"),
    ("square_none", SQUARE, "s", t("eq", "-9 m^2"), None, "no_solution"),
    ("beam_eq", BEAM, "L", t("eq", "20 mm"), POSITIVE, "ok"),
    ("beam_limit", BEAM, "L", t("le", "20 mm"), POSITIVE, "ok"),
    ("rocket", ROCKET, "mf", t("eq", "9000 m/s"), None, "ok"),
    ("mismatch", WALL, "R", t("eq", "6000 s"), None, "unit_mismatch"),
    ("no_closed_form", {"nodes": [inp("x", "1"), op("ex", "exp", "x"), op("f", "mul", "x", "ex")], "result": "f"},
     "x", t("eq", "2"), None, "no_closed_form"),
]


async def drive(command: list[str], name: str) -> dict:
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        calls, seconds = 0, {}
        for _round in range(3):
            for label, f, var, target, assumptions, want in SOLVES:
                t0 = time.perf_counter()
                args = {"formula": f, "variable": var, "target": target, "name": label}
                if assumptions:
                    args["assumptions"] = assumptions
                r = await s.call_tool("solve_for_variable", args)
                calls += 1
                answer = json.loads(r.content[0].text)
                said = answer["status"] if answer["status"] == "ok" else answer["refused"]["kind"]
                assert said == want, (label, said, answer.get("refused"))
                seconds[label] = round(time.perf_counter() - t0, 2)
        t0 = time.perf_counter()
        r = json.loads((await s.call_tool("solve_for_variable", {"formula": QUARTIC, "variable": "x", "target": t("eq", "7"),
                                                                  "name": "quartic"})).content[0].text)
        calls += 1
        stopped = r["refused"]["limit"]["name"] if r["refused"]["kind"] == "exceeds_limits" else r["refused"]["kind"]
        seconds["quartic"] = round(time.perf_counter() - t0, 2)
        alive = json.loads((await s.call_tool("solve_for_variable", {"formula": SQUARE, "variable": "s", "target": t("eq", "9 m^2"),
                                                                      "name": "alive", "assumptions": POSITIVE})).content[0].text)
        calls += 1
        assert alive["solution"]["value"] == "3 m", "the container answered after the stopped call"
        cid = subprocess.run(["docker", "ps", "-q", "--no-trunc", "--filter", f"name={name}"], capture_output=True, text=True).stdout.strip()
        peak_file = Path(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope/memory.peak")
        peak = int(peak_file.read_text()) if cid and peak_file.exists() else None
        return {"calls": calls, "seconds": seconds, "quartic": stopped, "alive_after": True, "container": cid[:12], "peak_bytes": peak}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="flo2-calc-solve:local")
    ap.add_argument("--cap", default="256m")
    ap.add_argument("--deadline", default=None, help="seconds, in place of the image's own (flo2.io's 20 s), to see the quartic stopped")
    args = ap.parse_args()
    name = f"flo2-calc-solve-measure-{uuid.uuid4().hex[:8]}"
    command = [
        "docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
        "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m", "--memory", args.cap, "--memory-swap", args.cap,
        "--cpus", "1", "--pids-limit", "64", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", "65534:65534", *(["-e", f"FLO2_CALC_DEADLINE={args.deadline}"] if args.deadline else []), args.image,
    ]
    out = anyio.run(drive, command, name)
    out.update(image=args.image, cap=args.cap, deadline=args.deadline or "the image's")
    if out["peak_bytes"] is not None:
        out["peak_mib"] = round(out["peak_bytes"] / 1048576, 1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
