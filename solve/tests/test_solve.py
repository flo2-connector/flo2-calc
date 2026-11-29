"""Solving a formula for the design variable that meets a target, in-process.

req:calc-solves-a-formula-for-the-design-variable-that-meets-a-target (design 0bee0c00b35845f6): the value or
range, with units, kept as a record a decision can cite; every assumption the solution rests on stated on the
record; a solution that cannot be established refused with the reason, never guessed.
"""

from __future__ import annotations

import copy
import json
import time
from fractions import Fraction

import pytest
from conftest import BEAM, DIG, SQUARE, WALL, inp, op, target

from flo2_calc import limits as L
from flo2_calc import record as R
from flo2_calc import rederive as RD
from flo2_calc.errors import CallError, LimitExceeded
from flo2_calc_solve import rearrange as RA
from flo2_calc_solve.solve import solve


def nodes_of(rec: dict) -> dict[str, dict]:
    return {n["id"]: n for n in rec["graph"]["nodes"]}


def value_of(rec: dict, nid: str) -> str:
    return next(v["value"] for v in rec["values"] if v["node"] == nid)


def reruns(rec: dict) -> None:
    again = R.rerun(json.loads(R.file_bytes(rec)), L.Guard())
    assert again["status"] == "ok" and again["reproduces"] is True, again


# -- a value that meets a target, with its units --------------------------------------------------------------


def test_a_wall_is_solved_for_the_r_value_that_meets_the_load_exactly_with_its_units():
    answer, rec = solve(WALL, "R", target("eq", "6000 Btu/h"), "wall-r-value")
    assert answer["status"] == "ok"
    assert answer["solution"] == {"node": "R", "value": "14 ft^2*delta_degF*h/Btu"}  # 1200 * 70 / 6000, exactly
    assert answer["check"]["value"] == "0 Btu/h" and "exactly zero" in answer["check"]["reads"]
    assert answer["rearranged"]["solution"] == "R = A*dT/target"
    assert answer["record"]["file"] == "wall-r-value.calc.json"
    # An ordinary flo2-calc record, of flo2-calc's own schema, that re-runs on flo2-calc alone.
    assert rec["record_format"] == R.RECORD_FORMAT and rec["schema_version"] == R.SCHEMA_VERSION
    assert "sympy" not in json.dumps(rec["produced_by"]).lower()
    assert value_of(rec, "R") == "14 ft^2*delta_degF*h/Btu" and value_of(rec, "load") == "6000 Btu/h"
    reruns(rec)


def test_the_solution_comes_back_in_the_unit_asked_for_and_the_formula_is_checked_in_its_own():
    no_r = {"nodes": [n for n in WALL["nodes"] if n["id"] != "R"], "result": "load"}
    answer, rec = solve(no_r, "R", target("eq", "1758.4264210333333 W"), "wall-r-si", unit="m^2*K/W")
    assert answer["status"] == "ok"
    assert answer["solution"]["node"] == "R" and answer["solution"]["value"].endswith(" m^2*K/W")
    r = Fraction(answer["solution"].get("exact", answer["solution"]["value"]).split()[0])
    assert abs(r - Fraction("2.4655")) < Fraction(1, 1000)  # about R-14 in SI
    assert nodes_of(rec)["R"] == {**nodes_of(rec)["R"], "op": "convert", "unit": "m^2*K/W"}
    reruns(rec)


def test_a_variable_with_no_input_node_and_no_unit_is_a_malformed_call():
    no_r = {"nodes": [n for n in WALL["nodes"] if n["id"] != "R"], "result": "load"}
    with pytest.raises(CallError) as e:
        solve(no_r, "R", target("eq", "6000 Btu/h"), "x")
    assert e.value.path == "unit"


def test_a_target_that_measures_something_else_is_refused_naming_both_units():
    answer, rec = solve(WALL, "R", target("eq", "6000 s"), "x")
    assert rec is None and answer["status"] == "refused"
    assert answer["refused"]["kind"] == "unit_mismatch"
    assert "Btu/h" in answer["refused"]["reason"] and "s" in answer["refused"]["units"]


def test_a_variable_in_a_unit_that_cannot_give_the_target_is_refused():
    answer, rec = solve(WALL, "R", target("eq", "6000 Btu/h"), "x", unit="m")
    assert rec is None and answer["refused"]["kind"] == "unit_mismatch"


def test_a_mismatch_the_algebra_would_cancel_is_still_refused():
    # A*dT/R + A - A: SymPy cancels the + A - A, which adds an area to a power. flo2-calc reads the formula as written.
    f = {"nodes": [inp("A", "2 m^2"), inp("dT", "3 K"), inp("R", "1 m^2*K/W"), op("q", "div", "A", "R"),
                   op("q2", "mul", "q", "dT"), op("s", "add", "q2", "A"), op("f", "sub", "s", "A")], "result": "f"}
    answer, rec = solve(f, "R", target("eq", "6 W"), "x")
    assert rec is None and answer["refused"]["kind"] == "unit_mismatch" and answer["refused"]["node"] == "s"


def test_a_temperature_on_an_offset_scale_is_solved_as_a_temperature():
    f = {"nodes": [inp("UA", "100 W/delta_degC"), inp("Ti", "20 degC"), inp("To", "-5 degC"),
                   op("rise", "sub", "Ti", "To"), op("Q", "mul", "UA", "rise")], "result": "Q"}
    answer, rec = solve(f, "Ti", target("eq", "2000 W"), "indoor")
    assert answer["solution"]["value"] == "15 degC"
    assert answer["rearranged"]["solution"] == "Ti = To + target/UA"
    nodes = nodes_of(rec)
    assert nodes[nodes["Ti"]["args"][0]]["op"] == "add"  # To + (target / UA): a temperature plus a change
    reruns(rec)


def test_a_root_of_a_compound_unit_is_taken_in_si_and_its_value_is_labelled_rounded():
    answer, rec = solve(BEAM, "L", target("eq", "20 mm"), "span", [{"bound": "gt", "value": "0"}])
    assert answer["status"] == "ok"
    v = answer["solution"]
    assert v["value"].startswith("10.52859210361993968655375") and v["value"].endswith(" m") and "rounded" in v
    assert "zero within its bound" in answer["check"]["reads"]
    converted = [n for n in rec["graph"]["nodes"] if n["id"].endswith(".si")]
    assert converted and converted[0]["unit"] == "m^4"  # mm^4*GPa*mm/(kN/m) measures [length]^4: its root is m
    reruns(rec)


# -- every assumption on the record ---------------------------------------------------------------------------


def test_stated_assumptions_and_bounds_are_nodes_of_the_record():
    said = "steady state; no solar gain; R the whole assembly's"
    answer, rec = solve(WALL, "R", target("eq", "6000 Btu/h"), "wall-r-value",
                        [{"bound": "gt", "value": "0"}, {"stated": said, "source": "the person, 2026-11-29"}])
    nodes = nodes_of(rec)
    assert nodes["solve.assumed1"] == {"id": "solve.assumed1", "value": "true", "source": "the person, 2026-11-29", "note": said}
    assert nodes["solve.check.lower"]["op"] == "gt" and "Stated bound: R > 0" in nodes["solve.check.lower"]["note"]
    results = {r["node"]: r["value"] for r in rec["results"]}
    assert results["solve.check.lower"] == "true" and results["solve.assumed1"] == "true"
    by_basis = {a["basis"]: a for a in answer["assumptions"]}
    assert by_basis["stated in the call; recorded, not checked"]["assumption"] == said
    assert by_basis["stated bound on the design variable"]["assumption"] == "R > 0"
    reruns(rec)


def test_every_sign_the_rearrangement_took_is_checked_in_the_record():
    answer, rec = solve(WALL, "R", target("eq", "6000 Btu/h"), "wall-r-value")
    signs = [a for a in answer["assumptions"] if a["basis"].startswith("a sign the rearrangement took")]
    assert {a["assumption"] for a in signs} == {"A > 0", "dT > 0", "target > 0"}
    results = {r["node"]: r["value"] for r in rec["results"]}
    assert all(results[a["node"]] == "true" for a in signs)
    assert "taken as positive when the formula was rearranged" in nodes_of(rec)[signs[0]["node"]]["note"]


def test_a_bound_selects_the_branch_and_the_other_root_is_named_as_excluded():
    answer, rec = solve(SQUARE, "s", target("eq", "9 m^2"), "side", [{"bound": "gt", "value": "0"}])
    assert answer["solution"]["value"] == "3 m"
    assert answer["excluded"] == [{"candidate": "s = -sqrt(target)", "value": "-3 m",
                                   "excluded_because": "it fails the stated bound s > 0"}]
    reruns(rec)


def test_a_bound_with_a_value_needs_its_source_and_is_an_input_of_the_record():
    with pytest.raises(CallError) as e:
        solve(SQUARE, "s", target("eq", "9 m^2"), "side", [{"bound": "ge", "value": "1 m"}])
    assert e.value.path == "assumptions[0].source"
    answer, rec = solve(SQUARE, "s", target("eq", "9 m^2"), "side", [{"bound": "ge", "value": "1 m", "source": "the shop's least"}])
    assert answer["solution"]["value"] == "3 m"
    assert nodes_of(rec)["solve.lower"] == {"id": "solve.lower", "value": "1 m", "source": "the shop's least"}


# -- no solution, and more than one: said plainly, never guessed ----------------------------------------------


def test_no_solution_is_said_plainly_and_makes_no_record():
    answer, rec = solve(SQUARE, "s", target("eq", "-9 m^2"), "side")
    assert rec is None
    assert answer["refused"]["kind"] == "no_solution"
    assert answer["refused"]["reason"].startswith("No value of s makes area = -9 m^2.")
    assert "Nothing was guessed" in answer["refused"]["reason"]


def test_no_solution_within_the_stated_bounds_names_each_solution_and_why_it_was_excluded():
    answer, rec = solve(SQUARE, "s", target("eq", "9 m^2"), "side", [{"bound": "gt", "value": "5 m", "source": "the frame"}])
    assert rec is None and answer["refused"]["kind"] == "no_solution"
    assert [e["value"] for e in answer["refused"]["excluded"]] == ["-3 m", "3 m"]
    assert all("fails the stated bound s > 5 m" in e["excluded_because"] for e in answer["refused"]["excluded"])


def test_more_than_one_solution_is_said_plainly_and_none_is_picked():
    answer, rec = solve(SQUARE, "s", target("eq", "9 m^2"), "side")
    assert rec is None
    r = answer["refused"]
    assert r["kind"] == "more_than_one_solution"
    assert [x["value"] for x in r["solutions"]] == ["-3 m", "3 m"]
    assert "never picks one" in r["reason"] and '{"bound": "gt", "value": "0"}' in r["reason"]


def test_a_formula_with_no_closed_form_solution_is_refused_not_approximated():
    f = {"nodes": [inp("x", "1"), op("ex", "exp", "x"), op("f", "mul", "x", "ex")], "result": "f"}
    answer, rec = solve(f, "x", target("eq", "2"), "x")
    assert rec is None and answer["refused"]["kind"] == "no_closed_form"
    assert "never approximates" in answer["refused"]["reason"]


def test_a_formula_the_variable_only_reaches_through_another_operator_is_refused():
    f = {"nodes": [inp("x", "1"), op("c", "ceil", "x")], "result": "c"}
    answer, rec = solve(f, "x", target("eq", "2"), "x")
    assert rec is None and answer["refused"]["kind"] == "not_rearrangeable" and answer["refused"]["op"] == "ceil"


def test_the_rest_of_the_formula_may_use_any_operator():
    f = {"nodes": [inp("n", "10"), inp("k", "3"), op("ways", "choose", "n", "k"), inp("x", "1 m"),
                   op("total", "mul", "ways", "x")], "result": "total"}
    answer, rec = solve(f, "x", target("eq", "60 m"), "x")
    assert answer["solution"]["value"] == "1/2 m" or answer["solution"]["value"] == "0.5 m"


# -- a limit: the range ---------------------------------------------------------------------------------------


def test_a_limit_gives_the_range_of_r_values_that_keep_the_load_at_most_the_target():
    answer, rec = solve(WALL, "R", target("le", "6000 Btu/h"), "wall-r-range", [{"bound": "gt", "value": "0"}])
    assert answer["status"] == "ok"
    rng = answer["range"]
    assert rng["lower"] == {"value": "14 ft^2*delta_degF*h/Btu", "inclusive": True, "from": "the boundary, solved"}
    assert rng["upper"] is None
    assert rng["reads"] == "R >= 14 ft^2*delta_degF*h/Btu"
    slope = next(a for a in answer["assumptions"] if a["basis"] == "computed at the boundary")
    assert slope["node"] == "solve.falling" and slope["holds"] is True
    breaks = [a for a in answer["assumptions"] if a["basis"].startswith("checked: the formula has no break")]
    assert breaks and "outside the range" in breaks[0]["assumption"]
    reruns(rec)


def test_a_limit_from_below_is_bounded_by_the_stated_range():
    answer, rec = solve(DIG, "depth", target("le", "9.5 ft", "the survey's groundwater level"), "dig",
                        [{"bound": "ge", "value": "0"}])
    rng = answer["range"]
    assert rng["reads"] == "depth >= 0 ft and depth <= 7.5 ft"
    assert rng["upper"]["inclusive"] is True and rng["lower"]["from"] == "the stated bound"
    reruns(rec)


def test_a_strict_limit_leaves_the_boundary_out():
    answer, _rec = solve(DIG, "depth", target("lt", "9.5 ft"), "dig", [{"bound": "ge", "value": "0"}])
    assert answer["range"]["upper"]["inclusive"] is False and answer["range"]["reads"].endswith("depth < 7.5 ft")


def test_a_limit_whose_formula_breaks_in_the_range_is_refused():
    answer, rec = solve(WALL, "R", target("le", "6000 Btu/h"), "x")  # no range: R = 0 is a zero denominator
    assert rec is None and answer["refused"]["kind"] == "breaks_in_range"
    assert "R = 0" in answer["refused"]["reason"]


def test_a_limit_met_on_more_than_one_interval_is_refused():
    answer, rec = solve(SQUARE, "s", target("le", "9 m^2"), "x")  # -3 m <= s <= 3 m: two boundaries
    assert rec is None and answer["refused"]["kind"] == "more_than_one_solution"


def test_a_limit_with_no_boundary_in_the_range_is_refused_without_saying_which_side():
    answer, rec = solve(SQUARE, "s", target("le", "9 m^2"), "x", [{"bound": "gt", "value": "5 m", "source": "the frame"}])
    assert rec is None and answer["refused"]["kind"] == "no_boundary"


# -- the record lives on: rerun and rederive on flo2-calc -----------------------------------------------------


def test_a_kept_solution_is_re_derived_by_flo2_calc_and_its_checks_say_whether_it_still_stands():
    _answer, rec = solve(WALL, "R", target("eq", "6000 Btu/h"), "wall-r-value", [{"bound": "gt", "value": "0"}])
    moved, new = RD.rederive(json.loads(R.file_bytes(rec)), [{"input": "A", "value": "1500 ft^2", "source": "the plan, revised"}], L.Guard())
    assert new is not None
    assert value_of(new, "R") == "17.5 ft^2*delta_degF*h/Btu"  # 1500 * 70 / 6000
    assert value_of(new, "solve.residual") == "0 Btu/h"
    reruns(new)


# -- the host's limits ----------------------------------------------------------------------------------------


def test_a_rearrangement_past_the_deadline_is_stopped_with_its_reason(monkeypatch):
    def slow(spec):
        time.sleep(30)
        return {}

    monkeypatch.setattr(RA, "rearrange", slow)  # the forked process inherits it
    limits = L.Limits(deadline_ms=1500)
    started = time.monotonic()
    with pytest.raises(LimitExceeded) as e:
        solve(WALL, "R", target("eq", "6000 Btu/h"), "x", limits=limits, guard=L.Guard(limits))
    assert time.monotonic() - started < 5
    assert e.value.refusal["limit"]["name"] == "deadline"
    assert "while SymPy was rearranging the formula for R" in e.value.refusal["reason"]


# -- malformed calls ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change, path",
    [
        (lambda c: c["target"].pop("relation"), "target.relation"),
        (lambda c: c["target"].update(relation="equals"), "target.relation"),
        (lambda c: c["target"].pop("source"), "target.source"),
        (lambda c: c.update(variable="UA"), "variable"),
        (lambda c: c.update(variable="nothing"), "unit"),
        (lambda c: c.update(assumptions=[{"bound": "gt", "value": "0"}, {"bound": "ge", "value": "0"}]), "assumptions[1].bound"),
        (lambda c: c.update(assumptions=[{"guess": "x"}]), "assumptions[0]"),
        (lambda c: c["formula"]["nodes"][0].pop("source"), "graph.nodes"),
    ],
)
def test_a_malformed_call_names_the_field(change, path):
    call = {"formula": copy.deepcopy(WALL), "variable": "R", "target": target("eq", "6000 Btu/h"), "assumptions": None}
    change(call)
    with pytest.raises(CallError) as e:
        solve(call["formula"], call["variable"], call["target"], "x", call["assumptions"])
    assert e.value.path == path
