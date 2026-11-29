"""The one place SymPy is used: it REARRANGES a formula of bare symbols, and never computes a number.

dec:solving-ships-as-a-separate-helper-image-so-calc-stays-lean-and-exact (design 0bee0c00b35845f6): "SymPy
(pinned, with its own mpmath) only rearranges bare symbols there, and every number, assumption check and
verification is compiled into an ordinary calc graph, so a kept solve re-runs on calc alone."

What comes in is a plain description of the formula (`spec`, JSON-able; solve.py writes it): the nodes the design
variable passes through, each known quantity they take as a symbol with the sign its value has, and the target.
What goes out is plain too: each solution SymPy finds, and (for a limit) the formula's slope and the places it
could break, each COMPILED into flo2-calc nodes (add, sub, mul, div, neg, pow, sqrt, exp, ln, abs, min, max), so
flo2-calc computes and checks every one of them. Nothing here reads a value.

The guards, from the proof of concept of 2026-10-27
(fact:the-symbolic-proof-of-concept-passed-live-formulas-need-no-sympy-and-solving-works-when-calc-checks-every-answer-2026-10-27):
  - a difference is compiled as `sub`, never as a sum with a factor of -1 (an offset temperature may be
    subtracted, never negated);
  - roots SymPy split apart over a product of positive quantities are joined again (the 4th root of E*I*d/w is
    one root of one product, so its unit can be exact; E^(1/4) alone has none);
  - SymPy's `simplify` is never called (it moves a unit into an exponent);
  - a solution set SymPy cannot write as a finite list of closed forms is refused, never approximated;
  - SymPy's sign assumptions are only a help to it: flo2-calc checks every sign the rearrangement took, and every
    solution, in the graph it computes.

It runs in a process of its own (solve.py), so a rearrangement that runs past the host's deadline is stopped.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import sympy as sp
from sympy.core.sorting import default_sort_key

SYMPY_VERSION = sp.__version__

# The operators a design variable may pass through on its way to the formula's result. Every other flo2-calc
# operator may be used by the formula anywhere the variable does not reach: that part is a known quantity, a symbol.
REARRANGEABLE = ("add", "sub", "mul", "div", "neg", "pow", "sqrt", "exp", "ln", "log10", "abs", "min", "max", "convert")

SHOWN_CHARS = 600  # an expression longer than this is shown by its start and its length

CONSTANT_SOURCE = "a constant of the rearranged formula (flo2-calc-solve, SymPy only rearranging it)"


class Refused(Exception):
    """A rearrangement SymPy cannot give: said as a normal refusal."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


class _Formula:
    """The formula as SymPy reads it: one expression in the design variable `x`, the known quantities and the target."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.by_symbol: dict[sp.Symbol, str] = {}
        self.symbol_of: dict[str, sp.Symbol] = {}
        self.x = self._symbol(spec["variable"], spec.get("variable_sign"))
        self.target = self._symbol(spec["target"], spec["known"].get(spec["target"]))
        self.critical: list[tuple[str, str, sp.Expr]] = []  # (node, what must hold, the expression)
        exprs: dict[str, sp.Expr] = {}
        ops = spec["ops"]
        literals = spec.get("literals", {})

        def arg(a: str) -> sp.Expr:
            if a == spec["variable"]:
                return self.x
            if a in exprs:
                return exprs[a]
            return self._symbol(a, spec["known"].get(a))

        for nid in spec["order"]:
            op, args = ops[nid]["op"], ops[nid]["args"]
            a = [arg(v) for v in args]
            if op == "add":
                e = sp.Add(*a)
            elif op == "sub":
                e = a[0] - a[1]
            elif op == "mul":
                e = sp.Mul(*a)
            elif op == "div":
                if args[1] in exprs or args[1] == spec["variable"]:
                    self.critical.append((nid, "denominator", a[1]))
                e = a[0] / a[1]
            elif op == "neg":
                e = -a[0]
            elif op == "pow":
                ex = sp.Rational(literals[args[1]]) if args[1] in literals else a[1]
                if (args[0] in exprs or args[0] == spec["variable"]) and not (ex.is_Integer and ex > 0):
                    self.critical.append((nid, "denominator" if ex.is_Integer else "root", a[0]))
                e = sp.Pow(a[0], ex)
            elif op == "sqrt":
                if args[0] in exprs or args[0] == spec["variable"]:
                    self.critical.append((nid, "root", a[0]))
                e = sp.sqrt(a[0])
            elif op in ("ln", "log10"):
                if args[0] in exprs or args[0] == spec["variable"]:
                    self.critical.append((nid, "logarithm", a[0]))
                e = sp.log(a[0]) if op == "ln" else sp.log(a[0], 10)
            elif op == "exp":
                e = sp.exp(a[0])
            elif op == "abs":
                e = sp.Abs(a[0])
            elif op in ("min", "max"):
                if len(a) < 2:
                    raise Refused("not_rearrangeable", f'{op} of one array at node "{nid}" cannot be rearranged; solve takes single values.')
                e = (sp.Min if op == "min" else sp.Max)(*a)
            elif op == "convert":
                e = a[0]  # the same quantity in another unit: flo2-calc converts, the algebra does not change
            else:  # solve.py refuses these before it gets here
                raise Refused("not_rearrangeable", f'"{op}" at node "{nid}" cannot be rearranged.')
            exprs[nid] = e
        self.expr = exprs[spec["result"]]

    def _symbol(self, node: str, sign: str | None) -> sp.Symbol:
        if node in self.symbol_of:
            return self.symbol_of[node]
        kw: dict[str, bool] = {"real": True}
        if sign in ("positive", "negative", "nonnegative", "nonpositive"):
            kw[sign] = True
        s = sp.Symbol(f"q{len(self.symbol_of)}", **kw)
        self.symbol_of[node] = s
        self.by_symbol[s] = node
        return s

    def text(self, e: sp.Expr, most: int = SHOWN_CHARS) -> str:
        """An expression written with the graph's own node ids, for a person to read; past `most` characters, its
        start and its length."""
        t = sp.sstr(e.xreplace({s: sp.Symbol(n) for s, n in self.by_symbol.items()}))
        return t if len(t) <= most else f"{t[:most]}... ({len(t):,} characters in all)"


def _finite(solutions: Any, what: str) -> list[sp.Expr]:
    """The values in a solution set, when it is a finite list of closed forms (a superset is fine: flo2-calc checks
    each); else refused, never approximated."""
    if solutions is sp.S.EmptySet:
        return []
    if isinstance(solutions, sp.FiniteSet):
        return sorted(solutions.args, key=default_sort_key)
    if isinstance(solutions, sp.Union):
        out: list[sp.Expr] = []
        for part in solutions.args:
            out.extend(v for v in _finite(part, what) if v not in out)
        return out
    if isinstance(solutions, sp.Intersection):  # {values} within a domain SymPy could not settle: flo2-calc settles it
        finite = [p for p in solutions.args if isinstance(p, sp.FiniteSet)]
        if len(finite) == 1 and all(isinstance(p, (sp.FiniteSet, sp.Interval)) or p is sp.S.Reals for p in solutions.args):
            return sorted(finite[0].args, key=default_sort_key)
    if isinstance(solutions, sp.Complement) and isinstance(solutions.args[0], sp.FiniteSet):
        return sorted(solutions.args[0].args, key=default_sort_key)  # the points taken out are checked by flo2-calc
    if isinstance(solutions, sp.Interval) or solutions is sp.S.Reals:
        raise Refused(
            "not_determined",
            f"{what} holds for every value in a range ({sp.sstr(solutions)}), not for one value: the formula, as "
            "written, does not fix the design variable there.",
        )
    raise Refused(
        "no_closed_form",
        f"{what} has no solution SymPy can write as a finite list of closed forms (it answered "
        f"{type(solutions).__name__}). flo2-calc-solve never approximates one: give the formula in a form that can be "
        "rearranged, or search for the value with flo2-calc (evaluate the formula at the values you try).",
    )


class _Compiler:
    """SymPy expressions as flo2-calc nodes. Node ids begin with `prefix`; known quantities and the variable are
    their own nodes' ids."""

    def __init__(self, formula: _Formula, prefix: str) -> None:
        self.f = formula
        self.prefix = prefix
        self.nodes: list[dict[str, Any]] = []
        self.memo: dict[sp.Expr, str] = {}
        self.count = 0

    def _new(self, node: dict[str, Any]) -> str:
        self.count += 1
        nid = f"{self.prefix}{self.count}"
        self.nodes.append({"id": nid, **node})
        return nid

    def _const(self, q: sp.Rational) -> str:
        key = sp.Rational(q)
        if key in self.memo:
            return self.memo[key]
        text = str(Fraction(int(key.p), int(key.q)))
        nid = self._new({"value": text, "source": CONSTANT_SOURCE})
        self.memo[key] = nid
        return nid

    def compile(self, e: sp.Expr) -> str:
        if e in self.memo:
            return self.memo[e]
        nid = self._compile(e)
        self.memo[e] = nid
        return nid

    def _compile(self, e: sp.Expr) -> str:
        if isinstance(e, sp.Symbol):
            if e is self.f.x:
                return self.f.spec["variable"]
            if e in self.f.by_symbol:
                return self.f.by_symbol[e]
            raise Refused("not_rearrangeable", f"the rearranged form names {e}, which is not in the formula.")
        if e.is_Rational:
            if e < 0:
                return self._new({"op": "neg", "args": [self._const(-e)]})
            return self._const(e)
        if e is sp.pi:
            return self._new({"op": "pi", "args": []})
        if e is sp.E:
            return self._new({"op": "e", "args": []})
        if isinstance(e, sp.Add):
            return self._sum(e)
        if isinstance(e, sp.Mul):
            return self._product(e)
        if isinstance(e, sp.Pow):
            return self._power(e.base, e.exp)
        if isinstance(e, sp.exp):
            return self._new({"op": "exp", "args": [self.compile(e.args[0])]})
        if isinstance(e, sp.log):
            if len(e.args) != 1:
                raise Refused("not_rearrangeable", f"the rearranged form uses a logarithm to a base, {e}.")
            return self._new({"op": "ln", "args": [self.compile(e.args[0])]})
        if isinstance(e, sp.Abs):
            return self._new({"op": "abs", "args": [self.compile(e.args[0])]})
        if isinstance(e, (sp.Min, sp.Max)):
            return self._new({"op": "min" if isinstance(e, sp.Min) else "max", "args": [self.compile(a) for a in e.args]})
        raise Refused(
            "not_rearrangeable",
            f"the rearranged form uses {type(e).__name__} ({self.f.text(e)}), which flo2-calc does not compute; "
            "no solution was given.",
        )

    def _sum(self, e: sp.Expr) -> str:
        terms = list(sp.Add.make_args(e))
        terms.sort(key=default_sort_key)
        plus = [t for t in terms if not t.could_extract_minus_sign()]
        minus = [-t for t in terms if t.could_extract_minus_sign()]
        if plus:
            here = self.compile(plus[0]) if len(plus) == 1 else self._new({"op": "add", "args": [self.compile(t) for t in plus]})
        else:
            here = self._new({"op": "neg", "args": [self.compile(minus.pop(0))]})
        for t in minus:  # a difference stays a difference (an offset temperature is subtracted, never negated)
            here = self._new({"op": "sub", "args": [here, self.compile(t)]})
        return here

    def _product(self, e: sp.Expr) -> str:
        coeff, rest = e.as_coeff_Mul()
        if coeff.is_negative:
            return self._new({"op": "neg", "args": [self.compile(-e)]})
        factors = ([] if coeff == 1 else [coeff]) + list(sp.Mul.make_args(rest))
        # Roots SymPy split over a product of positive quantities are joined again: one root of one product.
        roots: dict[int, list[sp.Expr]] = {}
        num: list[sp.Expr] = []
        den: list[sp.Expr] = []
        for f in factors:
            base, ex = (f.base, f.exp) if isinstance(f, sp.Pow) else (f, sp.Integer(1))
            if f.is_Rational and not f.is_Integer:
                num.append(sp.Integer(f.p))
                den.append(sp.Integer(f.q))
            elif ex.is_Rational and not ex.is_Integer and base.is_positive:
                roots.setdefault(int(ex.q), []).append(sp.Pow(base, int(ex.p), evaluate=False) if ex.p != 1 else base)
            elif ex.is_Rational and ex.is_negative:
                den.append(sp.Pow(base, -ex, evaluate=False) if ex != -1 else base)
            else:
                num.append(f)
        for q, inside in sorted(roots.items()):
            if len(inside) == 1:
                num.append(sp.Pow(inside[0], sp.Rational(1, q), evaluate=False))
            else:
                num.append(sp.Pow(sp.Mul(*inside, evaluate=False), sp.Rational(1, q), evaluate=False))
        top = self._many("mul", num) if num else self._const(sp.Integer(1))
        if not den:
            return top
        return self._new({"op": "div", "args": [top, self._many("mul", den)]})

    def _many(self, op: str, items: list[sp.Expr]) -> str:
        if len(items) == 1:
            return self.compile(items[0])
        return self._new({"op": op, "args": [self.compile(i) for i in items]})

    def _power(self, base: sp.Expr, ex: sp.Expr) -> str:
        if isinstance(base, sp.Mul) and not base.is_commutative:  # never: SymPy's are commutative
            raise Refused("not_rearrangeable", "a non-commutative product.")
        if ex.is_Rational and ex.is_negative:
            return self._new({"op": "div", "args": [self._const(sp.Integer(1)), self._power(base, -ex)]})
        if ex == sp.Rational(1, 2):
            return self._new({"op": "sqrt", "args": [self._inner(base)]})
        if ex.is_Rational:
            return self._new({"op": "pow", "args": [self._inner(base), self._const(ex)]})
        return self._new({"op": "pow", "args": [self._inner(base), self.compile(ex)]})

    def _inner(self, base: sp.Expr) -> str:
        """The base of a power, which may be a product SymPy was asked not to evaluate."""
        if isinstance(base, sp.Mul):
            return self._product(base)
        if isinstance(base, sp.Pow):
            return self._power(base.base, base.exp)
        return self.compile(base)


def _compiled(f: _Formula, prefix: str, e: sp.Expr) -> dict[str, Any]:
    c = _Compiler(f, prefix)
    root = c.compile(e)
    return {"nodes": c.nodes, "root": root, "shown": f.text(e)}


def _candidate(f: _Formula, prefix: str, e: sp.Expr) -> dict[str, Any]:
    """One solution, compiled. A form with the imaginary unit in it is real only if its imaginary part is zero:
    that part is compiled too, for flo2-calc to decide."""
    if not e.has(sp.I):
        return _compiled(f, prefix, e)
    re, im = e.as_real_imag()
    if im == 0:
        return _compiled(f, prefix, re)
    out = {"shown": f.text(e), "complex": True}
    try:
        out["imaginary"] = _compiled(f, prefix + "im.", im)
    except Refused:
        out["imaginary"] = None
    return out


def rearrange(spec: dict[str, Any]) -> dict[str, Any]:
    """Every solution of formula = target for the design variable (and, for a limit, the slope and the breaks),
    compiled; or {"refused": {kind, reason}}."""
    try:
        f = _Formula(spec)
        what = f"{spec['result']} = {spec['target']}"
        if not f.expr.has(f.x):
            raise Refused(
                "not_determined",
                f"as SymPy reads it, the formula ({f.text(f.expr)}) does not depend on {spec['variable']}: no value of it "
                "changes whether the target is met.",
            )
        found = _finite(sp.solveset(sp.Eq(f.expr, f.target), f.x, sp.S.Reals), what)
        prefix = spec["prefix"]
        out: dict[str, Any] = {
            "formula": f.text(f.expr),
            "candidates": [_candidate(f, f"{prefix}{i + 1}.", e) for i, e in enumerate(found)],
        }
        if spec["relation"] != "eq":
            out["slope"] = _compiled(f, f"{prefix}slope.", sp.diff(f.expr, f.x))
            breaks = []
            # Where it breaks is asked of the variable as a bare real symbol: a zero outside the stated bounds is
            # then found, and flo2-calc checks it lies outside, rather than SymPy leaving it out on its word.
            bare = sp.Symbol("x_bare", real=True)
            for j, (node, kind, g) in enumerate(f.critical):
                zeros = _finite(sp.solveset(sp.Eq(g.xreplace({f.x: bare}), 0), bare, sp.S.Reals),
                                f"{f.text(g)} = 0 (the {kind} at node \"{node}\")")
                breaks.append({
                    "node": node,
                    "kind": kind,
                    "expression": f.text(g),
                    "zeros": [_candidate(f, f"{prefix}break{j + 1}.{k + 1}.", z) for k, z in enumerate(zeros)],
                })
            out["breaks"] = breaks
        return out
    except Refused as r:
        return {"refused": {"kind": r.kind, "reason": r.reason}}
