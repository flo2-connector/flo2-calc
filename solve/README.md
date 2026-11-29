# flo2-calc-solve

A formula solved for the design variable that meets a target, with units, kept as a record a decision can cite. "What
R-value keeps the wall's load at most 6,000 Btu/h?" "How deep can the dig go and stay 2 ft above groundwater?" "What
span keeps the beam's deflection at most 20 mm?"

It is an MCP server of its own, beside flo2-calc, in this repository's `solve/` folder, and it ships as a helper image
of its own. SymPy lives here and only here, so flo2-calc stays lean and exact. That is the owner's choice of
2026-10-27 in flo2-calc's design (`0bee0c00b35845f6`): `dec:solving-ships-as-a-separate-helper-image-so-calc-stays-lean-and-exact`,
under `dec:calc-keeps-live-formulas-and-solves-for-a-variable-proved-on-a-test-case-first`, for
`req:calc-solves-a-formula-for-the-design-variable-that-meets-a-target`.

**SymPy only rearranges. flo2-calc computes and checks every value.** The solution comes back as an ordinary flo2-calc
computation record (schema 13), and flo2-calc's `rerun_record` re-runs it with no SymPy anywhere.

## How it works

1. **The formula is a flo2-calc graph**: the same nodes `evaluate_graph` takes. Every input has its source. The design
   variable is one of its inputs. Its value, if given, is ignored, and its unit is the unit of the answer. It can also
   be an id the nodes take that has no node of its own; then give `unit`. flo2-calc first evaluates the formula once
   with the variable at 1 of its unit. A formula whose units do not agree, or a target that measures something else,
   is refused as flo2-calc refuses it.
2. **Everything the variable does not reach is a known quantity.** flo2-calc computes it, and SymPy sees it only as a
   bare symbol, told the sign its value has (or no sign).
   - SymPy runs in a process of its own, stopped at the host's deadline. It finds every solution of
     `formula = target` as closed forms.
   - Each solution is compiled into flo2-calc nodes: `add`, `sub`, `mul`, `div`, `neg`, `pow`, `sqrt`, `exp`, `ln`,
     `abs`, `min` and `max`.
3. **Each solution is put back.** One graph per solution holds:
   - the known part, the target, the bounds and the stated assumptions;
   - the solution's nodes and the variable (`convert` to its unit);
   - the formula itself again, and the residual `result - target`;
   - a check of every sign the rearrangement took, and of every bound stated on the variable.

   flo2-calc evaluates it. A solution is excluded, with the reason, when its value is not real, when it fails a stated
   bound, or when its residual is not zero within its bound.
4. **Exactly one left: that graph is the record.** None: `no_solution`, said plainly, naming each solution SymPy found
   and why it was excluded. More than one: `more_than_one_solution`, each named, and none picked. Then state the bound
   that selects the one you mean, and solve again.
5. **A limit is solved through its boundary.** A limit is `le`, `lt`, `ge` or `gt`. The solve finds:
   - the one value in the stated range where the formula equals the target;
   - the sign of the formula's slope there (SymPy differentiates, and flo2-calc computes the slope);
   - that the formula has no break inside the range: every zero of a denominator, and of a root's or a logarithm's
     argument, lies outside the range (each computed and compared by flo2-calc).

   With those, the target is met on one side of the boundary, within the range. That interval is the answer, a `range`
   with its two ends.

## Every assumption is on the record

Each is a node of the record, and the reply lists them in `assumptions`, each with its `basis`:

| Basis | Example | Checked |
|---|---|---|
| a bound stated on the design variable | `R > 0` (`{"bound": "gt", "value": "0"}`) | yes, a comparison node |
| a sign the rearrangement took, from the value | `A > 0` | yes, `A > -A`, true in any unit |
| stated in words in the call | `"steady state; no solar gain"` | no: recorded as a true input with the text as its note |
| no break in the range (a limit) | the denominator `R` is zero at `R = 0`, outside the range | yes |
| the slope at the boundary (a limit) | `d/dR = -A*dT/R**2` is negative there | yes |

A bound is how a branch is chosen. `{"bound": "gt", "value": "0"}` selects the positive root, and for a limit it is the
range. A bound of `"0"` needs no unit and no source. Any other bound value has its unit and a `source`. Give at most
one lower bound and one upper bound.

## Never guessed

Each of these is a normal reply with status `refused`, a `kind` and a reason, and no record:

| kind | when |
|---|---|
| `no_solution` | no value meets an equality, within the stated bounds |
| `more_than_one_solution` | more than one does (or, for a limit, the target is met on more than one interval) |
| `no_boundary` | a limit's formula never equals the target in the range: met everywhere or nowhere, and it does not say which |
| `breaks_in_range` | a limit's formula has a zero denominator, or a root's or logarithm's argument at zero, inside the range |
| `no_closed_form` | SymPy cannot write the solutions as a finite list of closed forms (`x e^x = a`, most quintics) |
| `not_determined` | the formula does not fix the variable (every value in a range meets it) |
| `not_rearrangeable` | the variable reaches the result through an operator not in the list above, or SymPy's form needs one flo2-calc lacks (a `Piecewise`) |
| `unit_mismatch`, `offset_temperature`, `type_mismatch` | the formula, the variable's unit and the target do not agree |
| `undecidable` | a check a rounded value's bound cannot decide |
| `exceeds_limits` | a host limit, the deadline among them (it also stops SymPy) |
| `too_large` | SymPy's rearranging was stopped by the host, most likely at its memory cap; the server answers the next call |

A malformed call is an error naming the field (`Malformed call. target.relation: ...`), as flo2-calc's are.

## The tool

| Tool | Class | What it does |
|---|---|---|
| `solve_for_variable` | writes | the value (a limit: the range), its check, its assumptions, what was excluded, and the record as a file (`calcfile:///<name>.calc.json`) |

Arguments: `formula`, `variable`, `target` (`{"relation": "eq" | "le" | "lt" | "ge" | "gt", "value", "source"}`;
the relation is never defaulted), `name`. Optional: `assumptions`, `unit` and `supports`.

An example: the wall, `load = A * dT / R`.

```json
{"formula": {"nodes": [
   {"id": "A", "value": "1200 ft^2", "source": "the plan"},
   {"id": "dT", "value": "70 delta_degF", "source": "design temperatures"},
   {"id": "R", "value": "13 ft^2*delta_degF*h/Btu", "source": "the wall as drawn"},
   {"id": "UA", "op": "div", "args": ["A", "R"]},
   {"id": "load", "op": "mul", "args": ["UA", "dT"]}], "result": "load"},
 "variable": "R",
 "target": {"relation": "le", "value": "6000 Btu/h", "source": "the heating budget"},
 "name": "wall-r-range",
 "assumptions": [{"bound": "gt", "value": "0"}, {"stated": "steady state; no solar gain"}]}
```

The reply, abridged (`formula`, `working`, `exactness` and `inputs_bound` left out here):

```json
{"status": "ok", "solved_for": "R", "target": "load <= 6000 Btu/h",
 "range": {"variable": "R", "lower": {"value": "14 ft^2*delta_degF*h/Btu", "inclusive": true, "from": "the boundary, solved"},
           "upper": null, "reads": "R >= 14 ft^2*delta_degF*h/Btu"},
 "boundary": {"node": "R", "value": "14 ft^2*delta_degF*h/Btu"},
 "check": {"node": "solve.residual", "value": "0 Btu/h", "reads": "load - target = 0 Btu/h with R as solved (exactly zero)"},
 "assumptions": [
   {"assumption": "R > 0", "basis": "stated bound on the design variable", "node": "solve.check.lower", "holds": true},
   {"assumption": "A > 0", "basis": "a sign the rearrangement took, from the value", "node": "solve.sign1", "holds": true},
   {"assumption": "dT > 0", "basis": "a sign the rearrangement took, from the value", "node": "solve.sign2", "holds": true},
   {"assumption": "target > 0", "basis": "a sign the rearrangement took, from the value", "node": "solve.sign3", "holds": true},
   {"assumption": "steady state; no solar gain", "basis": "stated in the call; recorded, not checked", "node": "solve.assumed1"},
   {"assumption": "the denominator R (node \"UA\") is zero at R = 0, outside the range (0 <= 0)",
    "basis": "checked: the formula has no break in the range", "node": "solve.break1.outside", "holds": true},
   {"assumption": "The slope of load in R at the boundary is negative (d/dR = -A*dT/R**2), so the formula falls through the target there.",
    "basis": "computed at the boundary", "node": "solve.falling", "holds": true}],
 "rearranged": {"formula": "A*dT/R", "solution": "R = A*dT/target",
                "by": "SymPy, rearranging only (flo2-calc-solve 0.1.0); flo2-calc 0.15.0 computed and checked every value"},
 "record": {"status": "computed", "file": "wall-r-range.calc.json", "uri": "calcfile:///wall-r-range.calc.json", "...": "..."},
 "next": "Link this record to the decision it supports ..."}
```

An irrational solution is labelled `rounded`, as flo2-calc labels one. For example, the span that keeps a beam's
deflection at 20 mm is `10.5285921036199396865537512144 m`, with `error_at_most` 5e-29 m. Its check is zero within its
bound. A root of a compound unit is taken in SI base units: `mm^4*GPa*mm/(kN/m)` measures [length]^4, so it is
converted to `m^4` first. That `convert` node is in the record.

## The record lives on in flo2-calc

- `rerun_record` (flo2-calc) re-runs it to the same content. flo2-calc needs no SymPy for that.
- `rederive_record` (flo2-calc) re-computes the same solution with changed inputs. Its checks (the residual, the
  signs, the bounds) then say whether that solution still stands. To find the solution anew after an input changes,
  solve again.

## Limits

The limits are flo2-calc's own, set by flo2-calc's variables (`FLO2_CALC_DEADLINE` and the rest; flo2-calc's README,
"Limits"), because flo2-calc does every computation. The deadline also stops SymPy: its rearranging runs in a forked
process, which is killed at the deadline, and the reply is the normal `exceeds_limits` refusal. If the host's memory
cap stops that process, the kernel takes it first, not the server (`oom_score_adj` 1000), and the reply is `too_large`.
The image's `ENV` is flo2.io's profile, so the broker passes none.

## Measurements

`solve/tools/measure.py` was run on 2026-11-29 with the image built from this folder, under flo2-tool-sandbox's flags
(no network, a read-only root, a 64 MB /tmp, user 65534, one CPU, 64 processes, no swap). The session made 32 calls:
ten kinds of solve three times each, a general quartic in symbols, and a solve after it.

| Cap | Peak (memory.peak) | The quartic |
|---|---|---|
| 256m | 149.5 MiB, 153.3 MiB | SymPy answers after about 9 s with a `Piecewise` form, refused (`not_rearrangeable`) |
| 192m | 152.0 MiB | the same |
| 128m | 128.0 MiB (the cap) | SymPy's process stopped by the kernel; `too_large`; the next call answered |
| 256m, `--deadline 5` | 113.3 MiB | stopped at the deadline (`exceeds_limits`); the next call answered |

Every other solve took 0.01 to 0.28 s. **The cap this supports is 192m.** At 128m (flo2-calc's own cap) the heaviest
SymPy work is stopped cleanly, and everything else answers. The image is 347 MB as docker lists it.

## Working on it

Its environment is its own: SymPy 1.14.0 needs mpmath < 1.4, and flo2-calc's test oracle pins mpmath 1.4.1.

```sh
uv venv -p 3.12 /tmp/flo2-calc-solve-venv
uv pip install --python /tmp/flo2-calc-solve-venv/bin/python . './solve[test]'
cd solve && /tmp/flo2-calc-solve-venv/bin/python -m pytest -v
docker build -f solve/Dockerfile -t flo2-calc-solve:local .   # from the repository's root
```

- `tests/test_solve.py`: every kind of answer, in process. A value meeting a target, exact and rounded. The units
  carried, and every mismatch refused. A temperature on an offset scale. A root of a compound unit. Every assumption on
  the record. A bound selecting a branch. No solution, more than one, no closed form. A limit's range and its refusals.
  The record re-run and re-derived by flo2-calc. The deadline stopping SymPy. Malformed calls.
- `tests/test_server.py`: over a real MCP session. The one tool and its class, `--version`, the record as a file, the
  record re-run by flo2-calc's own `rerun_record` over MCP, refusals as normal replies, malformed calls as errors, and
  the server answering again after a solve stopped at its deadline. CI's `solve-image` job asks the image this, under
  a 192m cap.
- `tests/test_manifests.py`: the plugin in both formats.

## What flo2 needs to host it

It is a NEW helper, not a change to flo2-calc's. flo2-calc's tools, image and pin are unchanged by it.

- An image pin of its own, built with `docker build -f solve/Dockerfile .` from a commit of this repository.
- A broker entry under a 192m cap.
- A door allow-list for its one tool, `solve_for_variable`, classed write. Its `calcfile:///` record is kept as
  flo2-calc's are.

## Changes

### 0.1.0 (2026-11-29)

First release: `solve_for_variable`, as above. It is built on flo2-calc 0.15.0.
