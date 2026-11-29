"""The `flo2-calc-solve` command: an MCP server over stdio, and nothing else.

    flo2-calc-solve
    flo2-calc-solve --version

It writes no file and reads none: every record comes back inside its reply. Its limits are flo2-calc's, set the
same way, by flo2-calc's variables (FLO2_CALC_DEADLINE, FLO2_CALC_MAX_DIGITS, FLO2_CALC_MAX_REPLY_BYTES,
FLO2_CALC_MAX_ANSWER_CHARS and the rest; flo2-calc's README, "Limits"), because flo2-calc does every computation
of a solve; the deadline also stops SymPy's rearranging. Unset, they are flo2-calc's laptop defaults. A setting it
cannot use stops it at start-up with the reason. `--version` imports neither the MCP SDK nor SymPy.
"""

from __future__ import annotations

import argparse
import os
import sys

from flo2_calc_solve import __version__

SETTINGS = (
    "FLO2_CALC_DEADLINE", "FLO2_CALC_MAX_DIGITS", "FLO2_CALC_MAX_REPLY_BYTES", "FLO2_CALC_MAX_ARRAY_BYTES",
    "FLO2_CALC_MAX_EXACT_ELEMENTS", "FLO2_CALC_MAX_ARRANGEMENTS", "FLO2_CALC_MAX_SHAPLEY_FACTORS",
    "FLO2_CALC_MAX_PRIME_DIGITS", "FLO2_CALC_MAX_FACTOR_DIGITS", "FLO2_CALC_MAX_ANSWER_CHARS",
)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="flo2-calc-solve",
        description=(
            "flo2-calc-solve: a formula solved for the design variable that meets a target, as an MCP server over "
            "stdio. SymPy rearranges; flo2-calc computes and checks. Its limits are flo2-calc's variables "
            "(FLO2_CALC_DEADLINE and the rest)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"flo2-calc-solve {__version__}")
    parser.parse_args(argv)
    from flo2_calc import limits as L

    try:
        limits = L.from_settings(*(os.environ.get(k) for k in SETTINGS))
    except ValueError as e:
        sys.exit(f"flo2-calc-solve: {e}")

    from flo2_calc_solve.server import build_server

    build_server(limits).run()
