"""Solve a formula for the design variable that meets a target: SymPy rearranges, flo2-calc computes and checks.

req:calc-solves-a-formula-for-the-design-variable-that-meets-a-target (design 0bee0c00b35845f6): "Given a formula,
a target (an equality or a limit) and which input is the design variable, calc gives the value or range of that
variable that meets it, with units, kept as a record a decision can cite. Every assumption the solution rests on
(a quantity positive, which root or branch, a range of validity) is stated on the record; a solution calc cannot
establish under stated assumptions is refused with the reason, never guessed."

How (dec:solving-ships-as-a-separate-helper-image-so-calc-stays-lean-and-exact):

1. The formula is a flo2-calc graph; the design variable is one of its inputs (or an id its nodes name with no node
   of its own). flo2-calc reads the graph and evaluates it once with the variable at 1 of its unit, so a formula
   whose units do not agree, or a target that measures something else, is refused as flo2-calc refuses it.
2. Every node the variable does not reach is a known quantity: flo2-calc computes it, and SymPy gets it as a bare
   symbol with the sign its value has (or none). SymPy (rearrange.py, in a process of its own, stopped at the
   host's deadline) finds every solution of formula = target, as closed forms, and compiles each into flo2-calc
   nodes.
3. Each solution is put back: one graph per solution holds the known quantities, the solution's nodes, the variable
   (converted to its unit), the formula itself again, the residual formula - target, a check of every sign the
   rearrangement took and a check of every bound stated on the variable. flo2-calc evaluates it. A solution whose
   value is not real, which fails a stated bound, or whose residual is not zero within its bound, is excluded,
   with the reason.
4. Exactly one solution left: its graph is the record, an ordinary flo2-calc record that re-runs on flo2-calc
   alone. None: "no solution", said plainly. More than one: "more than one solution", each named, and never one
   picked: the caller states the assumption that selects one.
5. A LIMIT (<=, <, >=, >) is solved through its boundary: the one value in the stated range where formula = target,
   the sign of the formula's slope there (computed by flo2-calc), and a check that the formula has no break (a zero
   denominator, or a root's or a logarithm's argument at zero) inside the range. With those, the target is met on
   one side of the boundary, within the range: that interval is the answer.
"""

from __future__ import annotations

import hashlib
import json
import os
import select
import signal
import time
import warnings
from fractions import Fraction
from typing import Any

from flo2_calc import __version__ as CALC_VERSION
from flo2_calc import limits as L
from flo2_calc import record as R
from flo2_calc import units as U
from flo2_calc.errors import CallError, LimitExceeded, at
from flo2_calc.evaluator import (
    ID,
    MAX_NOTE,
    WORKING_REST_RECORD,
    Evaluation,
    InputNode,
    OpNode,
    Quantity,
    evaluate,
    evaluation_json,
    evaluation_order,
    exactness,
    parse_value,
    read_graph,
    read_nodes,
    shown_back,
    shown_json,
    value_json,
)

from flo2_calc_solve import __version__
from flo2_calc_solve.rearrange import REARRANGEABLE

RELATIONS = {"eq": "=", "le": "<=", "lt": "<", "ge": ">=", "gt": ">"}
LOWER, UPPER = ("gt", "ge"), ("lt", "le")
UNITS_KINDS = ("unit_mismatch", "offset_temperature", "type_mismatch")  # refused at the probe: the formula's units
NOT_REAL_KINDS = ("out_of_domain", "division_by_zero", "undefined")  # a candidate that is no real value
REST_RECORD = 'in the record this reply returns ("values", "formula" and "working" hold every one)'
SOLVED_BY = f"flo2-calc-solve {__version__}"


# -- reading the call -----------------------------------------------------------------------------------------


def _read_formula(formula: Any, variable: Any) -> tuple[list[dict[str, Any]], str, str, int | None]:
    """(the formula's nodes as given, its result's id, the variable's id, the index of its input node or None)."""
    if not isinstance(formula, dict) or not isinstance(formula.get("nodes"), list) or not formula["nodes"]:
        raise CallError("formula", 'the formula is a flo2-calc graph: {"nodes": [...], "result": "<id>"}.')
    unknown = [k for k in formula if k not in ("nodes", "result")]
    if unknown:
        raise CallError(at("formula", unknown[0]), 'a formula has only "nodes" and, optionally, "result" (one id).')
    nodes = formula["nodes"]
    for i, n in enumerate(nodes):
        if not isinstance(n, dict) or not isinstance(n.get("id"), str):
            raise CallError(at(at("formula", "nodes"), i), 'each node is an object with an "id".')
    result = formula.get("result", nodes[-1]["id"])
    if not isinstance(result, str):
        raise CallError(at("formula", "result"), "a formula has ONE result, the quantity the target is about: give its id.")
    if not isinstance(variable, str) or not ID.match(variable):
        raise CallError("variable", "the design variable is the id of one of the formula's inputs, e.g. \"R\".")
    index = None
    for i, n in enumerate(nodes):
        if n["id"] == variable:
            if "op" in n:
                raise CallError(
                    "variable",
                    f'"{variable}" is computed by the formula (it has an "op"); the design variable is an input: one of '
                    "its leaves, or an id its nodes take that has no node of its own.",
                )
            index = i
    return nodes, result, variable, index


def _unit_of(nodes: list[dict[str, Any]], index: int | None, variable: str, unit: Any) -> str:
    """The variable's unit as text ("" for a plain number): `unit` when given, else its input node's."""
    if unit is not None:
        if not isinstance(unit, str):
            raise CallError("unit", 'the unit is text as flo2-calc spells it, e.g. "ft^2*degF*h/Btu", or "" for a plain number.')
        text = unit.strip()
        path = "unit"
    elif index is not None:
        raw = nodes[index].get("value")
        _text, q = parse_value(raw, at(at(at("formula", "nodes"), index), "value"))
        if not isinstance(q, Quantity):
            raise CallError(at(at(at("formula", "nodes"), index), "value"), f'"{variable}" must be a number with its unit to be solved for.')
        return U.format_unit(q.unit)
    else:
        raise CallError(
            "unit",
            f'"{variable}" has no input node in the formula, so give its unit ("unit": "<unit>", or "" for a plain '
            "number): the solution comes back in it, and a solution that measures anything else is refused.",
        )
    _t, q = parse_value(f"1 {text}" if text else "1", path)
    if not isinstance(q, Quantity):
        raise CallError(path, "the variable is a number with a unit.")
    return U.format_unit(q.unit)


def _read_target(target: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(target, dict):
        raise CallError("target", 'the target is {"relation": "eq", "value": "30000 Btu/h", "source": "..."}.')
    unknown = [k for k in target if k not in ("relation", "value", "source", "note")]
    if unknown:
        raise CallError(at("target", unknown[0]), 'a target has "relation", "value", "source" and, optionally, "note".')
    rel = target.get("relation")
    if rel not in RELATIONS:
        raise CallError(
            at("target", "relation"),
            'say how the formula\'s result must meet the value: "eq" (equal to it), or a limit: "le" (at most), "lt" '
            '(below), "ge" (at least) or "gt" (above). Never defaulted.',
        )
    if "source" not in target:
        raise CallError(at("target", "source"), "a target needs its source: where the value comes from (a requirement, a code, the person).")
    return rel, {k: v for k, v in target.items() if k != "relation"}


def _read_assumptions(assumptions: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """({"lower": bound, "upper": bound}, [stated]) from the call's assumptions."""
    if assumptions is None:
        return {}, []
    if not isinstance(assumptions, list):
        raise CallError("assumptions", "the assumptions are a list.")
    bounds: dict[str, dict[str, Any]] = {}
    stated: list[dict[str, Any]] = []
    for i, a in enumerate(assumptions):
        path = at("assumptions", i)
        if not isinstance(a, dict):
            raise CallError(path, 'an assumption is {"bound": "gt", "value": "0"} or {"stated": "<text>"}.')
        if "bound" in a:
            unknown = [k for k in a if k not in ("bound", "value", "source", "note")]
            if unknown:
                raise CallError(at(path, unknown[0]), 'a bound has "bound", "value", and "source" (unless the value is "0").')
            if a["bound"] not in LOWER + UPPER:
                raise CallError(at(path, "bound"), 'a bound on the variable is "gt" (>), "ge" (>=), "lt" (<) or "le" (<=).')
            side = "lower" if a["bound"] in LOWER else "upper"
            if side in bounds:
                raise CallError(at(path, "bound"), f"give the variable one {side} bound (the tightest one you mean).")
            value = a.get("value")
            zero = isinstance(value, (str, int)) and str(value).strip() in ("0", "0.0")
            if not zero and "source" not in a:
                raise CallError(at(path, "source"), 'a bound other than "0" needs its source: where the limit comes from.')
            bounds[side] = {**a, "zero": zero, "path": path}
        elif "stated" in a:
            unknown = [k for k in a if k not in ("stated", "source")]
            if unknown:
                raise CallError(at(path, unknown[0]), 'a stated assumption has "stated" (its text) and, optionally, "source".')
            if not isinstance(a["stated"], str) or not a["stated"].strip() or len(a["stated"]) > MAX_NOTE:
                raise CallError(at(path, "stated"), f"a stated assumption is text of 1 to {MAX_NOTE} characters.")
            stated.append(a)
        else:
            raise CallError(path, 'an assumption is a bound on the variable ({"bound": "gt", "value": "0"}) or one stated in words ({"stated": "..."}).')
    return bounds, stated


def _prefix(ids: set[str]) -> str:
    """A prefix no id of the formula begins with, for the nodes the solve adds."""
    n = 1
    while True:
        p = "solve" if n == 1 else f"solve{n}"
        if not any(i == p or i.startswith(p + ".") for i in ids):
            return p
        n += 1


# -- running SymPy, stopped at the deadline -------------------------------------------------------------------


def _rearranged(spec: dict[str, Any], guard: L.Guard, variable: str) -> dict[str, Any]:
    """rearrange.rearrange(spec), in a process of its own, stopped at the host's deadline (a SymPy call nothing
    else interrupts). The answer comes back as JSON over a pipe."""
    from flo2_calc_solve import rearrange as RA

    guard.node, guard.op = variable, "solve (SymPy rearranging the formula)"
    guard.check_time()
    seconds = max(0.0, (guard.limits.deadline_ms - guard.elapsed_ms()) / 1000)
    read_end, write_end = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # "multi-threaded, use of fork() may lead to deadlocks"
        pid = os.fork()
    if pid == 0:  # the child: SymPy, then the answer, then out without running anything else of the parent's
        code = 0
        try:
            try:  # if the host's memory cap is reached, the kernel stops this process first, not the server
                with open("/proc/self/oom_score_adj", "w") as f:
                    f.write("1000")
            except OSError:
                pass
            os.close(read_end)
            out = json.dumps(RA.rearrange(spec)).encode("utf-8")
        except BaseException as e:  # noqa: BLE001 - said to the parent, which says it as a fault
            out = json.dumps({"crashed": f"{type(e).__name__}: {e}"}).encode("utf-8")
            code = 1
        try:
            view = memoryview(out)
            while view:
                view = view[os.write(write_end, view):]
        finally:
            os._exit(code)
    os.close(write_end)
    chunks: list[bytes] = []
    ends = time.monotonic() + seconds
    try:
        while True:
            left = ends - time.monotonic()
            if left <= 0 or not select.select([read_end], [], [], left)[0]:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                try:
                    while True:  # past the deadline by now; the guard says so in its own words
                        guard.check_time()
                        time.sleep(0.005)
                except LimitExceeded as e:
                    e.refusal["reason"] = (
                        f"this call passed this host's deadline of {L.seconds_text(guard.limits.deadline_ms)} while SymPy "
                        f"was rearranging the formula for {variable}, and that was stopped. The calculation was stopped "
                        "cleanly; nothing was cut short or guessed."
                    )
                    e.refusal["reached"]["nodes_done"] = e.refusal["reached"]["nodes"] = 0
                    raise
            chunk = os.read(read_end, 1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(read_end)
    _pid, status = os.waitpid(pid, 0)
    if not chunks and os.WIFSIGNALED(status):
        return {"refused": {
            "kind": "too_large",
            "reason": f"SymPy's rearranging of the formula for {variable} was stopped by this host (signal "
                      f"{os.WTERMSIG(status)}), most likely at its memory cap: the solution's closed form is too large "
                      "to find here. The server is unharmed. Solve it with flo2-calc-solve on a machine with more room, "
                      "or give the formula in a simpler form.",
        }}
    answer = json.loads(b"".join(chunks).decode("utf-8")) if chunks else {"crashed": "the rearranging process gave no answer"}
    if "crashed" in answer:
        raise RuntimeError(f"rearranging the formula failed: {answer['crashed']}")
    guard.node = guard.op = None
    return answer


# -- the graphs flo2-calc evaluates ---------------------------------------------------------------------------


SI = {"[length]": "m", "[mass]": "kg", "[time]": "s", "[current]": "A", "[temperature]": "K", "[substance]": "mol",
      "[luminosity]": "cd"}


def _si_unit(q: Any, root: int) -> str | None:
    """The SI base unit of a quantity's dimension, when its `root`-th root is whole in every base unit; else None."""
    if not isinstance(q, Quantity):
        return None
    dims = U.dimension(q.unit)
    if not dims or any(d not in SI or p % root for d, p in dims):
        return None
    num = [f"{SI[d]}^{p}" if p != 1 else SI[d] for d, p in dims if p > 0]
    den = [f"{SI[d]}^{-p}" if p != -1 else SI[d] for d, p in dims if p < 0]
    top = "*".join(num) or "1"
    if not den:
        return top
    bottom = den[0] if len(den) == 1 else "(" + "*".join(den) + ")"
    return f"{top}/{bottom}" if num else f"1/{bottom}"


def _evaluate(nodes: list[dict[str, Any]], results: list[str] | None, guard: L.Guard,
              fixes: dict[str, dict[str, Any]] | None = None, ours: str = "solve") -> Evaluation:
    """A graph the solve composed, evaluated by flo2-calc. A CallError here is a fault in flo2-calc-solve.

    A ROOT OF A COMPOUND UNIT: flo2-calc keeps a unit through a root only when the root of the unit as written is
    whole (m^2 to the 1/2 is m; mm^6*GPa/kN to the 1/4 is not, though it measures [length]^4). When a root the
    solve composed is refused so, and its argument's DIMENSION has a whole root, the argument is converted to SI
    base units first (a `convert` node, exact) and the graph is evaluated again; `fixes` keeps each such node, so
    every later graph holding that root holds it too."""
    fixes = fixes if fixes is not None else {}
    while True:
        composed: list[dict[str, Any]] = []
        for n in nodes:
            if n["id"] in fixes and fixes[n["id"]] not in composed:
                composed.append(fixes[n["id"]])
            composed.append(n)
        try:
            g = read_nodes([(n, at("solve.nodes", i)) for i, n in enumerate(composed)], results)
        except CallError as e:
            raise RuntimeError(f"flo2-calc-solve composed a graph flo2-calc cannot read ({e.path}: {e.problem})") from e
        ev = evaluate(g, guard)
        r = ev.refusal
        if r is None or r["kind"] != "unit_mismatch" or r["op"] not in ("pow", "sqrt") or r["node"] in fixes:
            return ev
        if not r["node"].startswith(ours + "."):
            return ev
        node = next(n for n in composed if n["id"] == r["node"])
        root = 2
        if node["op"] == "pow":
            ex = ev.values.get(node["args"][1])
            if not isinstance(ex, Quantity) or ex.rounding is not None or ex.unit != ():
                return ev
            root = ex.magnitude.denominator
        si = _si_unit(ev.values.get(node["args"][0]), root)
        if si is None:
            return ev
        conv = {"id": f"{node['id']}.si", "op": "convert", "args": [node["args"][0]], "unit": si,
                "note": "In SI base units, so that the root of its unit is whole."}
        node["args"][0] = conv["id"]
        fixes[node["id"]] = conv


def _sign(q: Any) -> str | None:
    """The sign a known quantity's value has, as SymPy may take it: "positive", "negative" or None (zero, unknown,
    or a temperature on an offset scale, whose sign is its scale's)."""
    if not isinstance(q, Quantity) or U.scale_of(q.unit) is not None:
        return None
    err = q.rounding.error if q.rounding is not None else Fraction(0)
    if q.magnitude - err > 0:
        return "positive"
    if q.magnitude + err < 0:
        return "negative"
    return None


def _within_bound_of_zero(q: Any) -> bool:
    if not isinstance(q, Quantity):
        return False
    err = q.rounding.error if q.rounding is not None else Fraction(0)
    return abs(q.magnitude) <= err


def _refusal(kind: str, reason: str, **more: Any) -> dict[str, Any]:
    return {"status": "refused", "refused": {"kind": kind, "reason": reason, **more}, "result": None,
            "note": "No record was made: a record holds only a solution flo2-calc established."}


def _entry(ev: Evaluation, nid: str) -> dict[str, Any]:
    return {"node": nid, **value_json(ev.values[nid])}


class _Solve:
    def __init__(self, formula: Any, variable: Any, target: Any, assumptions: Any, unit: Any, guard: L.Guard) -> None:
        self.guard = guard
        self.nodes, self.result, self.var, index = _read_formula(formula, variable)
        self.unit = _unit_of(self.nodes, index, self.var, unit)
        self.relation, target_raw = _read_target(target)
        self.bounds, self.stated = _read_assumptions(assumptions)
        ids = {n["id"] for n in self.nodes} | {self.var}
        self.P = _prefix(ids)
        self.fixes: dict[str, dict[str, Any]] = {}
        self.T = "target" if "target" not in ids else f"{self.P}.target"
        self.RES = f"{self.P}.residual"
        # The formula read by flo2-calc, with the variable at 1 of its unit: every field checked, its path named.
        probe_var = {"id": self.var, "value": f"1 {self.unit}" if self.unit else "1", "source": "a probe of the formula's units"}
        probe_nodes = list(self.nodes)
        if index is None:
            probe_nodes.append(probe_var)
        else:
            probe_nodes[index] = probe_var
        self.graph = read_graph({"nodes": probe_nodes, "result": self.result}, "formula")
        R.check_sources(self.graph)  # a record needs every input's source: said before anything is solved
        self.target_node = {"id": self.T, **target_raw}
        read_nodes([(self.target_node, "target")])  # its value and source, read as an input's, paths named
        for side, b in self.bounds.items():
            if not b["zero"]:
                node = {"id": f"{self.P}.{side}", "value": b["value"], "source": b["source"], **({"note": b["note"]} if "note" in b else {})}
                read_nodes([(node, b["path"])])
                b["node"] = node
        by_id = self.graph.by_id()
        order = evaluation_order(self.graph)
        self.depends: set[str] = {self.var}
        for nid in order:
            n = by_id[nid]
            if isinstance(n, OpNode) and any(a in self.depends for a in n.args):
                self.depends.add(nid)
        if self.result not in self.depends:
            raise CallError("variable", f'the formula\'s result "{self.result}" does not use "{self.var}": nothing to solve for.')
        self.order = [nid for nid in order if nid in self.depends and nid != self.var]
        self.by_id = by_id
        given = {n["id"]: n for n in self.nodes}
        self.known_nodes = [given[nid] for nid in (n["id"] for n in self.nodes) if nid not in self.depends]
        self.dependent_nodes = [given[nid] for nid in (n["id"] for n in self.nodes) if nid in self.depends and nid != self.var]

    # -- steps 1 and 2: the probe, the known quantities, and SymPy's solutions

    def probe(self) -> dict[str, Any] | None:
        """The formula's units, checked by evaluating it once with the variable at 1 of its unit."""
        nodes = list(self.graph.to_json()["nodes"]) + [self.target_node, {"id": self.RES, "op": "sub", "args": [self.result, self.T]}]
        ev = _evaluate(nodes, None, self.guard, self.fixes, self.P)
        if ev.refusal is not None and ev.refusal["kind"] in UNITS_KINDS + ("exceeds_limits",):
            if ev.refusal["kind"] == "exceeds_limits":
                raise LimitExceeded(ev.refusal)
            r = ev.refusal
            return _refusal(
                r["kind"],
                f"The formula's units do not agree with {self.var} in {self.unit or 'a plain number'} and the target "
                f"({self.target_node['value']}): {r['reason']} Nothing was solved.",
                node=r["node"], op=r["op"], **({"units": r["units"]} if "units" in r else {}),
            )
        return None

    def spec(self) -> dict[str, Any] | dict[str, dict[str, Any]]:
        for nid in self.order:
            op = self.by_id[nid].op
            if op not in REARRANGEABLE:
                return {"refused": _refusal(
                    "not_rearrangeable",
                    f'{self.var} reaches the result through "{op}" at node "{nid}", which flo2-calc-solve cannot rearrange '
                    f"(it rearranges {', '.join(REARRANGEABLE)}). Anything the variable does not pass through may use "
                    "every flo2-calc operator.",
                    node=nid, op=op,
                )}
        known_ev = _evaluate(self.known_nodes + [self.target_node], None, self.guard, self.fixes, self.P)
        if known_ev.refusal is not None:
            if known_ev.refusal["kind"] == "exceeds_limits":
                raise LimitExceeded(known_ev.refusal)
            out = evaluation_json(known_ev)
            out["note"] = "The formula's known part (what does not depend on the variable) was refused, so nothing was solved."
            return {"refused": out}
        self.known_values = known_ev.values
        used: set[str] = {self.T}
        literals: dict[str, str] = {}
        for nid in self.order:
            n = self.by_id[nid]
            for k, a in enumerate(n.args):
                if a in self.depends:
                    continue
                v = known_ev.values[a]
                if not isinstance(v, Quantity):
                    return {"refused": _refusal(
                        "type_mismatch",
                        f'"{a}" is not a single number with its unit, and solving takes single numbers (node "{nid}").',
                        node=nid, op=n.op,
                    )}
                node = self.by_id[a]
                if n.op == "pow" and k == 1 and isinstance(node, InputNode) and v.unit == () and v.rounding is None:
                    literals[a] = str(v.magnitude)  # an exponent written as a number is part of the formula's form
                    continue
                used.add(a)
        self.signs = {a: _sign(self.known_values[a]) for a in sorted(used)}
        var_sign = None
        lower, upper = self.bounds.get("lower"), self.bounds.get("upper")
        if lower is not None and lower["zero"]:
            var_sign = "positive" if lower["bound"] == "gt" else "nonnegative"
        elif upper is not None and upper["zero"]:
            var_sign = "negative" if upper["bound"] == "lt" else "nonpositive"
        return {
            "variable": self.var,
            "variable_sign": var_sign,
            "target": self.T,
            "result": self.result,
            "relation": self.relation,
            "order": self.order,
            "ops": {nid: {"op": self.by_id[nid].op, "args": list(self.by_id[nid].args)} for nid in self.order},
            "known": {a: s for a, s in self.signs.items() if s is not None},
            "literals": literals,
            "prefix": f"{self.P}.",
        }

    # -- step 3: each solution, put back and checked by flo2-calc

    def _stated_nodes(self) -> list[dict[str, Any]]:
        return [
            {"id": f"{self.P}.assumed{i + 1}", "value": True, "source": s.get("source", "stated in the solve_for_variable call"),
             "note": s["stated"]}
            for i, s in enumerate(self.stated)
        ]

    def _bound_nodes(self) -> list[dict[str, Any]]:
        return [b["node"] for b in (self.bounds.get("lower"), self.bounds.get("upper")) if b is not None and "node" in b]

    def _bound_checks(self, of: str, tag: str) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
        """Nodes checking each stated bound on the value node `of`; and (check id, what it says)."""
        nodes: list[dict[str, Any]] = []
        checks: list[tuple[str, str]] = []
        for side in ("lower", "upper"):
            b = self.bounds.get(side)
            if b is None:
                continue
            ref = f"{self.P}.{side}"
            shown = str(b["value"]) if not b["zero"] else "0"
            if b["zero"]:  # x > 0 is x > -x: true of a quantity in any unit, so "0" needs none
                ref = f"{self.P}.{tag}{side}.neg"
                nodes.append({"id": ref, "op": "neg", "args": [of]})
            cid = f"{self.P}.{tag}{side}"
            says = f"{of} {RELATIONS[b['bound']]} {shown}"
            nodes.append({"id": cid, "op": b["bound"], "args": [of, ref],
                          "note": f"Stated bound: {self.var} {RELATIONS[b['bound']]} {shown}. The solution rests on it."})
            checks.append((cid, says))
        return nodes, checks

    def _sign_checks(self) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
        nodes: list[dict[str, Any]] = []
        checks: list[tuple[str, str]] = []
        for i, (a, s) in enumerate((a, s) for a, s in self.signs.items() if s is not None):
            cid = f"{self.P}.sign{i + 1}"
            nodes.append({"id": f"{cid}.neg", "op": "neg", "args": [a]})
            rel = "gt" if s == "positive" else "lt"
            says = f"{a} {'>' if s == 'positive' else '<'} 0"
            nodes.append({"id": cid, "op": rel, "args": [a, f"{cid}.neg"],
                          "note": f"{says}: taken as {s} when the formula was rearranged (its value is), so the solution "
                                  "rests on it; with a value of the other sign, solve again."})
            checks.append((cid, says))
        return nodes, checks

    def _graph(self, cand: dict[str, Any], extra: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """One solution's graph, and what is in it: the known part, the target, the bounds and stated assumptions,
        the solution, the variable, the formula again, the residual and every check."""
        var_node = {
            "id": self.var, "op": "convert", "args": [cand["root"]], "unit": self.unit,
            "note": (f"{self.var}, solved for: the value that makes {self.result} {RELATIONS[self.relation] if self.relation == 'eq' else 'equal'} "
                     f"the target, {self.var} = {cand['shown']} as SymPy rearranged the formula ({SOLVED_BY}); computed "
                     "here, put back into the formula, and checked below.")[:MAX_NOTE],
        }
        residual = {"id": self.RES, "op": "sub", "args": [self.result, self.T],
                    "note": f"The check: {self.result} - target with {self.var} as solved. Zero (within its bound, for a "
                            "rounded value) is the formula meeting the target."}
        sign_nodes, signs = self._sign_checks()
        bound_nodes, bounds = self._bound_checks(self.var, "check.")
        stated = self._stated_nodes()
        nodes = (self.known_nodes + [self.target_node] + self._bound_nodes() + stated + cand["nodes"] + [var_node]
                 + self.dependent_nodes + [residual] + sign_nodes + bound_nodes + (extra or []))
        return nodes, {"signs": signs, "bounds": bounds, "stated": [n["id"] for n in stated]}

    def _not_real(self, cand: dict[str, Any]) -> str | None:
        """For a form with the imaginary unit in it: the reason it is not real, decided by flo2-calc, or None."""
        im = cand.get("imaginary")
        if im is None:
            return None
        check = f"{self.P}.im.check"
        nodes = (self.known_nodes + [self.target_node] + im["nodes"]
                 + [{"id": f"{check}.neg", "op": "neg", "args": [im["root"]]}, {"id": check, "op": "ne", "args": [im["root"], f"{check}.neg"]}])
        ev = _evaluate(nodes, [check, im["root"]], self.guard, self.fixes, self.P)
        if ev.refusal is not None and ev.refusal["kind"] == "exceeds_limits":
            raise LimitExceeded(ev.refusal)
        if ev.ok and ev.values[check] is True:
            return f"it is not a real value: its imaginary part, {im['shown']}, is {value_json(ev.values[im['root']])['value']}"
        return None

    def check(self, cand: dict[str, Any], extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """{"ok": Evaluation, ...} for a solution that stands, {"excluded": why} for one that does not, or
        {"refused": answer} when flo2-calc cannot decide."""
        if cand.get("complex"):
            why = self._not_real(cand)
            if why is not None:
                return {"excluded": why}
            return {"refused": _refusal(
                "undecidable",
                f"SymPy wrote a solution with the imaginary unit in it ({cand['shown']}), and flo2-calc could not decide "
                "whether it is real for these values, so nothing is claimed about it, and no solution was given.",
            )}
        nodes, parts = self._graph(cand, extra)
        ev = _evaluate(nodes, None, self.guard, self.fixes, self.P)
        if ev.refusal is not None:
            r = ev.refusal
            if r["kind"] == "exceeds_limits":
                raise LimitExceeded(r)
            if r["kind"] in NOT_REAL_KINDS:
                return {"excluded": f"it has no real value for these inputs, or the formula is not defined there: {r['reason']}"}
            out = evaluation_json(ev)
            out["note"] = (f"flo2-calc could not settle the solution {self.var} = {cand['shown']} (at node \"{r['node']}\"), "
                           "so no solution was given. No record was made.")
            return {"refused": out}
        for cid, says in parts["signs"]:
            if ev.values[cid] is not True:  # SymPy was told a sign the value does not have: a fault
                raise RuntimeError(f"the sign check {says} does not hold, though the sign was read from the value")
        for cid, says in parts["bounds"]:
            if ev.values[cid] is not True:
                return {"excluded": f"it fails the stated bound {self.var} {says.split(' ', 1)[1]}", "value": _entry(ev, self.var)}
        if not _within_bound_of_zero(ev.values[self.RES]):
            return {"excluded": "put back into the formula, it does not meet the target (residual "
                                f"{value_json(ev.values[self.RES])['value']})", "value": _entry(ev, self.var)}
        return {"ok": ev, "parts": parts, "nodes": nodes}


def solve(formula: Any, variable: Any, target: Any, name: Any, assumptions: Any = None, unit: Any = None,
          supports: Any = None, limits: L.Limits = L.LAPTOP, guard: L.Guard | None = None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """(the answer, the record or None). Raises CallError for a malformed call, LimitExceeded at a host's limit."""
    guard = guard if guard is not None else L.Guard(limits)
    name_ = R.check_name(name)
    supports_ = R.check_supports(supports)
    s = _Solve(formula, variable, target, assumptions, unit, guard)
    refused = s.probe()
    if refused is not None:
        return refused, None
    spec = s.spec()
    if "refused" in spec:
        return spec["refused"], None
    got = _rearranged(spec, guard, s.var)
    if "refused" in got:
        r = got["refused"]
        return _refusal(r["kind"], r["reason"] + " No solution was given."), None
    stood: list[tuple[dict[str, Any], dict[str, Any]]] = []
    excluded: list[dict[str, Any]] = []
    extra_slope = None
    if s.relation != "eq":
        slope = got["slope"]
        neg = {"id": f"{s.P}.slope.neg", "op": "neg", "args": [slope["root"]]}
        extra_slope = slope["nodes"] + [neg,
                                         {"id": f"{s.P}.rising", "op": "gt", "args": [slope["root"], neg["id"]]},
                                         {"id": f"{s.P}.falling", "op": "lt", "args": [slope["root"], neg["id"]]}]
    for cand in got["candidates"]:
        c = s.check(cand, extra_slope)
        if "refused" in c:
            return c["refused"], None
        if "excluded" in c:
            excluded.append({"candidate": f"{s.var} = {cand['shown']}", **({"value": c["value"]["value"]} if "value" in c else {}),
                             "excluded_because": c["excluded"]})
        else:
            stood.append((cand, c))
    where = _bounds_text(s)
    target_text = f"{s.result} {RELATIONS[s.relation]} {s.target_node['value']}"
    if s.relation == "eq":
        if not stood:
            return _refusal(
                "no_solution",
                f"No value of {s.var}{where} makes {target_text}. SymPy found {len(got['candidates'])} solution(s) of the "
                f"formula ({got['formula']}) for {s.var}, and flo2-calc computed each one: "
                + ("; ".join(f"{e['candidate']}: {e['excluded_because']}" for e in excluded) if excluded else "there are none")
                + ". Nothing was guessed and no record was made.",
                formula=got["formula"], excluded=excluded,
            ), None
        if len(stood) > 1:
            return _refusal(
                "more_than_one_solution",
                f"More than one value of {s.var}{where} makes {target_text}: "
                + ", ".join(f"{s.var} = {_entry(c['ok'], s.var)['value']}" for _cand, c in stood)
                + ". flo2-calc-solve never picks one: state the assumption that selects the one you mean (a bound such as "
                '{"bound": "gt", "value": "0"} for ' + f"{s.var} > 0, or a range of validity), and solve again.",
                formula=got["formula"],
                solutions=[{"solution": f"{s.var} = {cand['shown']}", **_entry(c["ok"], s.var)} for cand, c in stood],
                excluded=excluded,
            ), None
        cand, c = stood[0]
        return _answer(s, cand, c["nodes"], c["parts"], [s.var, s.RES], got, excluded, name_, supports_, None, guard)
    return _solve_limit(s, got, stood, excluded, name_, supports_, guard, where, target_text)


def _bounds_text(s: _Solve) -> str:
    said = [f"{s.var} {RELATIONS[b['bound']]} {'0' if b['zero'] else b['value']}" for b in (s.bounds.get("lower"), s.bounds.get("upper")) if b]
    return f" with {' and '.join(said)}" if said else ""


def _solve_limit(s: _Solve, got: dict[str, Any], stood: list[Any], excluded: list[dict[str, Any]], name_: str,
                 supports_: Any, guard: L.Guard, where: str, target_text: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """A limit through its boundary: one boundary in the range, the slope's sign there, and no break in the range."""
    if not stood:
        return _refusal(
            "no_boundary",
            f"No value of {s.var}{where} makes {s.result} equal {s.target_node['value']}, so {target_text} holds for every "
            f"{s.var} in the range or for none, and flo2-calc-solve does not say which: evaluate the formula at one value "
            "of the range with flo2-calc to see. "
            + ("Solutions excluded: " + "; ".join(f"{e['candidate']}: {e['excluded_because']}" for e in excluded) + "." if excluded else ""),
            formula=got["formula"], excluded=excluded,
        ), None
    if len(stood) > 1:
        return _refusal(
            "more_than_one_solution",
            f"{s.result} equals {s.target_node['value']} at more than one value of {s.var}{where} ("
            + ", ".join(f"{s.var} = {_entry(c['ok'], s.var)['value']}" for _cand, c in stood)
            + f"), so the values meeting {target_text} are not one interval there. flo2-calc-solve never picks one: state a "
            "range for the variable (a lower and an upper bound) that holds the one boundary you mean, and solve again.",
            formula=got["formula"],
            solutions=[{"boundary": f"{s.var} = {cand['shown']}", **_entry(c["ok"], s.var)} for cand, c in stood],
            excluded=excluded,
        ), None
    cand, c = stood[0]
    ev = c["ok"]
    rising, falling = ev.values[f"{s.P}.rising"], ev.values[f"{s.P}.falling"]
    if rising is not True and falling is not True:
        return _refusal(
            "undecidable",
            f"At the boundary {s.var} = {_entry(ev, s.var)['value']} the formula's slope is zero, so which side meets "
            f"{target_text} is not decided by the slope; no range was given.",
        ), None
    # The breaks: every zero of a denominator, or of a root's or a logarithm's argument, must lie outside the range.
    break_nodes: list[dict[str, Any]] = []
    break_checks: list[tuple[str, str]] = []
    lower, upper = s.bounds.get("lower"), s.bounds.get("upper")
    count = 0
    for b in got["breaks"]:
        for z in b["zeros"]:
            count += 1
            cid = f"{s.P}.break{count}.outside"
            if z.get("complex"):
                if s._not_real(z) is not None:
                    continue
                return _refusal("undecidable", f"The {b['kind']} {b['expression']} (node \"{b['node']}\") is zero at "
                                f"{z['shown']}, and flo2-calc could not decide whether that is real; no range was given."), None
            outside, says = _outside(s, z["root"], cid, lower, upper)
            zev = _evaluate(s.known_nodes + [s.target_node] + s._bound_nodes() + z["nodes"] + outside, None, guard, s.fixes, s.P)
            if zev.refusal is not None:
                if zev.refusal["kind"] == "exceeds_limits":
                    raise LimitExceeded(zev.refusal)
                if zev.refusal["kind"] in NOT_REAL_KINDS:
                    continue  # no real zero there
                out = evaluation_json(zev)
                out["note"] = f"flo2-calc could not settle where the {b['kind']} {b['expression']} is zero; no range was given."
                return out, None
            if not outside or zev.values[cid] is not True:
                return _refusal(
                    "breaks_in_range",
                    f"The formula breaks inside the range{where or ' (no range was stated)'}: the {b['kind']} "
                    f"{b['expression']} (node \"{b['node']}\") is zero at {s.var} = {value_json(zev.values[z['root']])['value']}, "
                    f"so the target is not met on one side of a single boundary. State a range for {s.var} that leaves it "
                    "out, and solve again.",
                ), None
            break_nodes += z["nodes"] + outside
            break_checks.append((cid, f"the {b['kind']} {b['expression']} (node \"{b['node']}\") is zero at {s.var} = "
                                      f"{z['shown']}, outside the range ({z['shown']} {says})"))
    slope_id = f"{s.P}.rising" if rising is True else f"{s.P}.falling"
    slope_nodes = [n for n in got["slope"]["nodes"]] + [
        {"id": f"{s.P}.slope.neg", "op": "neg", "args": [got["slope"]["root"]]},
        {"id": slope_id, "op": "gt" if rising is True else "lt", "args": [got["slope"]["root"], f"{s.P}.slope.neg"],
         "note": f"The slope of {s.result} in {s.var} at the boundary is {'positive' if rising is True else 'negative'} "
                 f"(d/d{s.var} = {got['slope']['shown']}), so the formula {'rises' if rising is True else 'falls'} through the "
                 "target there."},
    ]
    nodes, parts = s._graph(cand, slope_nodes + break_nodes)
    parts["slope"] = slope_id
    parts["breaks"] = break_checks
    above = (rising is True) == (s.relation in ("ge", "gt"))  # the side of the boundary that meets the target
    return _answer(s, cand, nodes, parts, [s.var, s.RES], got, excluded, name_, supports_, above, guard)


def _outside(s: _Solve, z: str, cid: str, lower: Any, upper: Any) -> tuple[list[dict[str, Any]], str]:
    """Nodes checking the value node `z` lies outside the stated range (none, when no range was stated)."""
    nodes: list[dict[str, Any]] = []
    tests: list[str] = []
    said: list[str] = []
    for side, b in (("lower", lower), ("upper", upper)):
        if b is None:
            continue
        ref = f"{s.P}.{side}"
        if b["zero"]:
            ref = f"{cid}.{side}.neg"
            nodes.append({"id": ref, "op": "neg", "args": [z]})
        # outside (lo, ...) is z <= lo; outside [lo, ...) is z < lo; and the same above.
        op = {"gt": "le", "ge": "lt", "lt": "ge", "le": "gt"}[b["bound"]]
        tid = f"{cid}.{side}"
        nodes.append({"id": tid, "op": op, "args": [z, ref]})
        tests.append(tid)
        said.append(f"{RELATIONS[op]} {'0' if b['zero'] else b['value']}")
    if not tests:
        return [], ""
    if len(tests) == 1:
        nodes[-1]["id"] = cid
    else:
        nodes.append({"id": cid, "op": "or", "args": tests})
    return nodes, " or ".join(said)


def _answer(s: _Solve, cand: dict[str, Any], nodes: list[dict[str, Any]], parts: dict[str, Any], head: list[str],
            got: dict[str, Any], excluded: list[dict[str, Any]], name_: str, supports_: Any, above: bool | None,
            guard: L.Guard) -> tuple[dict[str, Any], dict[str, Any]]:
    checks = [cid for cid, _ in parts["signs"]] + [cid for cid, _ in parts["bounds"]]
    if "slope" in parts:
        checks.append(parts["slope"])
    checks += [cid for cid, _ in parts.get("breaks", [])]
    results = head + checks + parts["stated"]
    ev = _evaluate(nodes, results, guard, s.fixes, s.P)
    if ev.refusal is not None:  # the graph that stood once must stand again
        if ev.refusal["kind"] == "exceeds_limits":
            raise LimitExceeded(ev.refusal)
        raise RuntimeError(f"the solution's graph did not evaluate again: {ev.refusal['reason']}")
    rec = R.build(ev, name_, supports_)
    data = R.file_bytes(rec)
    by_node = {v["node"]: v for v in rec["results"]}
    assumptions = (
        [{"assumption": says, "basis": "stated bound on the design variable", "node": cid, "holds": True} for cid, says in parts["bounds"]]
        + [{"assumption": says, "basis": "a sign the rearrangement took, from the value", "node": cid, "holds": True}
           for cid, says in parts["signs"]]
        + [{"assumption": n, "basis": "stated in the call; recorded, not checked", "node": nid}
           for nid, n in ((nid, next(x["note"] for x in nodes if x["id"] == nid)) for nid in parts["stated"])]
        + [{"assumption": says, "basis": "checked: the formula has no break in the range", "node": cid, "holds": True}
           for cid, says in parts.get("breaks", [])]
    )
    if "slope" in parts:
        assumptions.append({"assumption": next(x["note"] for x in nodes if x["id"] == parts["slope"]),
                            "basis": "computed at the boundary", "node": parts["slope"], "holds": True})
    residual = by_node[s.RES]
    answer: dict[str, Any] = {"status": "ok", "solved_for": s.var, "target": f"{s.result} {RELATIONS[s.relation]} {s.target_node['value']}"}
    if above is None:
        answer["solution"] = by_node[s.var]
    else:
        answer["range"] = _range(s, ev, by_node[s.var], above)
        answer["boundary"] = by_node[s.var]
    answer["check"] = {**residual, "reads": f"{s.result} - target = {residual['value']} with {s.var} as solved"
                       + (" (zero within its bound)" if "rounded" in residual else " (exactly zero)")}
    answer["assumptions"] = assumptions
    if excluded:
        answer["excluded"] = excluded
    answer["rearranged"] = {
        "formula": got["formula"], "solution": f"{s.var} = {cand['shown']}",
        "by": f"SymPy, rearranging only ({SOLVED_BY}); flo2-calc {CALC_VERSION} computed and checked every value",
    }
    answer["record"] = {
        "status": rec["status"], "file": f"{name_}{R.SUFFIX}", "uri": f"{R.URI_PREFIX}{name_}{R.SUFFIX}",
        "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "content_hash": rec["content_hash"],
    }
    answer.update(shown_json(shown_back(ev, rec["values"]), WORKING_REST_RECORD))
    answer["exactness"] = exactness(ev)
    answer["inputs_bound"] = R.inputs_bound(rec)
    answer["next"] = (
        "Link this record to the decision it supports in the design (an Artifact that documents the decision), and "
        "quote the solution there with its assumptions: each is a node of the record, and a stated one is recorded, "
        "not checked. The record is an ordinary flo2-calc record: flo2-calc's rerun_record re-runs it on flo2-calc "
        "alone, and rederive_record re-computes this solution with changed inputs (its checks say whether it still "
        "stands); when an input changes, solve again to find the solution anew."
    )
    answer["withheld"] = {"values": {"shown": 0, "left_out": len(rec["values"]), "where": REST_RECORD}}
    return answer, rec


def _range(s: _Solve, ev: Evaluation, boundary: dict[str, Any], above: bool) -> dict[str, Any]:
    """The interval of the variable that meets the target: from the boundary to the range's end on the side that
    meets it."""
    closed = s.relation in ("le", "ge")
    end_side = "upper" if above else "lower"
    b = s.bounds.get(end_side)
    end = None
    if b is not None:
        value = f"0 {s.unit}".strip() if b["zero"] else value_json(ev.values[f"{s.P}.{end_side}"])["value"]
        end = {"value": value, "inclusive": b["bound"] in ("ge", "le"), "from": "the stated bound"}
    at_boundary = {"value": boundary["value"], "inclusive": closed, "from": "the boundary, solved"}
    if "rounded" in boundary:
        at_boundary["rounded"] = boundary["rounded"]
    lower, upper = (at_boundary, end) if above else (end, at_boundary)

    def side(x: dict[str, Any] | None, low: bool) -> str:
        if x is None:
            return ""
        return f"{s.var} {('>=' if x['inclusive'] else '>') if low else ('<=' if x['inclusive'] else '<')} {x['value']}"

    reads = " and ".join(t for t in (side(lower, True), side(upper, False)) if t)
    return {"variable": s.var, "lower": lower, "upper": upper, "reads": reads}
