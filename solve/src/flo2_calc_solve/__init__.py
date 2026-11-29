"""flo2-calc-solve: a formula solved for the design variable that meets a target, over MCP.

SymPy rearranges the formula; flo2-calc computes and checks every value, and the solution comes back as an
ordinary flo2-calc record that re-runs on flo2-calc alone. It ships as a helper image of its own beside flo2-calc,
so flo2-calc stays lean and exact (dec:solving-ships-as-a-separate-helper-image-so-calc-stays-lean-and-exact,
design 0bee0c00b35845f6).

This module imports nothing: `--version` answers at once, and the rearranging process imports only SymPy.
"""

from __future__ import annotations

__version__ = "0.1.0"


def main(argv: list[str] | None = None) -> None:
    """The `flo2-calc-solve` command: an MCP server over stdio."""
    from flo2_calc_solve.cli import main as cli_main

    cli_main(argv)
