"""flo2-calc-solve's MCP tool, on the official MCP python-sdk 2.x (MCPServer), beside flo2-calc's own.

ONE TOOL, lower_snake_case (flo2's helper contract):

  solve_for_variable   writes   a formula solved for the design variable that meets a target: the value (or, for
                                a limit, the range), its assumptions and its checks, and the record as a file

"Writes" is the class flo2's door reads: the tool makes a file to keep (an ordinary flo2-calc computation record,
calcfile:///<name>.calc.json), and writes nothing anywhere itself. Errors follow flo2-calc's: a solution that
cannot be established is a NORMAL reply (status "refused", with its kind and reason); isError is only for a
malformed call, raised as ToolError naming the field.
"""

from __future__ import annotations

import functools
import json
from typing import Annotated, Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, EmbeddedResource, TextContent, TextResourceContents, ToolAnnotations
from pydantic import Field

from flo2_calc import limits as L
from flo2_calc import record as R
from flo2_calc.answer import fit
from flo2_calc.errors import CallError, LimitExceeded
from flo2_calc.evaluator import STOPPED_NEXT

from flo2_calc_solve import __version__
from flo2_calc_solve import solve as S
from flo2_calc_solve.rearrange import REARRANGEABLE

INSTRUCTIONS = (
    "flo2-calc-solve solves a formula for the design variable that meets a target, with units, and keeps the "
    "solution as a flo2-calc computation record a decision can cite (\"what R-value keeps the load at most 30,000 "
    "Btu/h\", \"how deep can the dig go and stay 2 ft above groundwater\"). Give the formula as a flo2-calc graph "
    "(the same nodes flo2-calc's evaluate_graph takes, every input with its source), name the design variable (one of "
    "its inputs; its value, if given, is ignored, and its unit is the unit of the answer), and the target: "
    "{\"relation\": \"eq\" | \"le\" | \"lt\" | \"ge\" | \"gt\", \"value\": \"30000 Btu/h\", \"source\": \"...\"}, the "
    "formula's result related to that value, never defaulted. SymPy only REARRANGES the formula; flo2-calc computes "
    "every value, puts each solution back into the formula and checks it. EVERY ASSUMPTION the solution rests on is "
    "a node of the record: a bound you state on the variable ({\"bound\": \"gt\", \"value\": \"0\"} for > 0, which "
    "also selects a branch, such as the positive root; a nonzero bound needs a source), each sign of a known quantity "
    "the rearrangement took (checked from its value), and anything you state in words ({\"stated\": \"...\"}, recorded, "
    "not checked). NEVER GUESSED: when no value meets the target, the answer says \"no solution\" (kind no_solution) "
    "with every solution SymPy found and why each was excluded; when more than one does, it says \"more than one "
    "solution\" (kind more_than_one_solution), names each, and picks none: state the bound that selects the one you "
    "mean and solve again. A formula SymPy cannot solve in closed form (x e^x = a, most quintics) is refused "
    "(no_closed_form); units that do not agree, or a variable's unit that cannot give the target, are refused as "
    "flo2-calc refuses them (unit_mismatch). A LIMIT (le, lt, ge, gt) is solved through its boundary: the one value "
    "in the stated range where the formula equals the target, the slope's sign there, and no break of the formula in "
    "the range, each computed by flo2-calc; the answer is the RANGE of the variable that meets it. The design variable "
    f"may reach the result only through {', '.join(REARRANGEABLE)}; the rest of the formula may use any flo2-calc "
    "operator. The record is an ordinary flo2-calc record: flo2-calc's rerun_record re-runs it with no SymPy, and its "
    "rederive_record re-computes the solution with changed inputs (its checks then say whether it still stands); to "
    "find the solution anew, solve again. flo2-calc-solve calculates and you reason: it never decides which formula "
    "applies, and a formula's constants come from the person or a document they can check, never from memory. It "
    "stands alone: it never calls reflow2 or anything else."
)

FORMULA_HELP = (
    'The formula, a flo2-calc graph: {"nodes": [...], "result": "<id>"}, as flo2-calc\'s evaluate_graph takes it '
    '(inputs {"id": "A", "value": "1200 ft^2", "source": "..."}, operations {"id": "load", "op": "div", "args": '
    '["UA", "R"]}). "result" is the ONE quantity the target is about (the last node when left out). The design '
    "variable is one of its inputs, or an id its nodes take with no node of its own (then give `unit`)."
)


def _text(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1)


def _reply(payload: dict[str, Any], files: tuple[tuple[str, str], ...] = ()) -> CallToolResult:
    content: list[Any] = [TextContent(type="text", text=_text(payload))]
    for name, body in files:
        content.append(
            EmbeddedResource(
                type="resource",
                resource=TextResourceContents(uri=f"{R.URI_PREFIX}{name}", mime_type="application/json", text=body),
            )
        )
    return CallToolResult(content=content, is_error=False)


def _stopped(refusal: dict[str, Any]) -> CallToolResult:
    return _reply({"status": "refused", "refused": refusal, "result": None,
                   "next": STOPPED_NEXT.split(" record_computation")[0] + " Solve it with flo2-calc-solve on a machine with more room."})


def _guarded(fn: Callable[..., CallToolResult]) -> Callable[..., CallToolResult]:
    """Every failure leaves as a ToolError whose text the agent can read; a limit passed leaves as a normal reply."""

    @functools.wraps(fn)
    def call(*args: Any, **kwargs: Any) -> CallToolResult:
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except LimitExceeded as e:
            return _stopped(e.refusal)
        except CallError as e:
            raise ToolError(f"Malformed call. {e.path}: {e.problem}") from e
        except Exception as e:  # noqa: BLE001 - a bug, said as one rather than hidden
            raise ToolError(
                f"flo2-calc-solve failed unexpectedly ({type(e).__name__}: {e}). This is a fault in flo2-calc-solve, "
                "not in the call; nothing was solved or written."
            ) from e

    return call


def build_server(limits: L.Limits = L.LAPTOP) -> MCPServer:
    """The server, under the host's limits for every call (flo2-calc's, limits.py)."""
    L.allow_int_text(limits.max_digits)
    server = MCPServer(
        name="flo2-calc-solve",
        version=__version__,
        instructions=INSTRUCTIONS + f" This flo2-calc-solve's limits: {limits.in_words()}. The deadline also stops "
        "SymPy's rearranging; a solve past a limit is stopped with its reason (status refused, kind exceeds_limits).",
    )

    @server.tool(
        name="solve_for_variable",
        title="Solve a formula for the design variable that meets a target",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
        description=(
            "Solve a formula (a flo2-calc graph) for its design variable so that the formula's result meets a target: "
            "equal to it (\"eq\"), or a limit (\"le\", \"lt\", \"ge\", \"gt\"). Returns the value (a limit: the range) "
            "with its unit, the check (the formula minus the target, put back), every assumption it rests on, each "
            "solution excluded and why, and the computation record (an embedded resource, calcfile:///<name>.calc.json), "
            "an ordinary flo2-calc record that re-runs on flo2-calc alone. No solution, more than one solution, no "
            "closed form, or units that do not agree each come back as status \"refused\" with the kind and the reason, "
            "never a guess and never a record. A call that cannot be read is an error naming the field."
        ),
    )
    @_guarded
    def solve_for_variable(
        formula: Annotated[dict[str, Any], Field(description=FORMULA_HELP)],
        variable: Annotated[str, Field(description='The design variable: the id of the input to solve for, e.g. "R".')],
        target: Annotated[
            dict[str, Any],
            Field(description='What the result must meet: {"relation": "eq" | "le" | "lt" | "ge" | "gt", "value": '
                  '"30000 Btu/h", "source": "<where the value comes from>"}; "note" optional. The relation is never defaulted.'),
        ],
        name: Annotated[str, Field(description='The record\'s name, e.g. "wall-r-value"; its file is <name>.calc.json.')],
        assumptions: Annotated[
            list[dict[str, Any]] | None,
            Field(description='Optional: what the solution may rest on. A bound on the variable, {"bound": "gt" | "ge" | '
                  '"lt" | "le", "value": "0"} ("0" in its unit; any other value with its unit and a "source"), at most '
                  'one lower and one upper; it selects a branch (the positive root) and, for a limit, is the range. Or '
                  'an assumption in words, {"stated": "steady state; no solar gain", "source": "..."}: recorded, not checked.'),
        ] = None,
        unit: Annotated[
            str | None,
            Field(description='Optional: the unit to give the variable in ("" for a plain number). Needed when the '
                  "variable has no input node of its own; otherwise its input's unit is used."),
        ] = None,
        supports: Annotated[
            str | dict[str, str] | None,
            Field(description='Optional: what this solution supports, free text or {"design_node": "dec:..."} (recorded, never resolved).'),
        ] = None,
    ) -> CallToolResult:
        guard = L.Guard(limits)
        answer, rec = S.solve(formula, variable, target, name, assumptions, unit, supports, limits, guard)
        if rec is None:
            return _reply(fit(answer, limits.max_answer_chars, "not kept: a refused solve makes no record"))
        data = R.file_bytes(rec)
        answer = fit(answer, limits.max_answer_chars, S.REST_RECORD)
        guard.check_reply(len(_text(answer).encode("utf-8")) + len(data))
        return _reply(answer, ((answer["record"]["file"], data.decode("utf-8")),))

    return server


TOOLS = ("solve_for_variable",)
READ_ONLY = {"solve_for_variable": False}
