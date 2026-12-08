"""Command-line interface for tokencut."""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from typing import Sequence

from . import __version__
from .core import GitDiffError, scan_git_diff, scan_paths, scan_text
from .mcp import serve_stdio
from .report import render_json, render_report

_BUDGET_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kKmM])?\s*$")


def parse_budget(value: str) -> int:
    """Parse a token budget integer with optional `k`/`m` suffix (e.g. `128k`, `1m`)."""
    match = _BUDGET_RE.match(value)
    if not match:
        raise argparse.ArgumentTypeError(
            f"Invalid budget '{value}'. Expected a positive integer or suffix like 128k / 1m."
        )
    multiplier = {"k": 1_000, "m": 1_000_000}.get((match.group(2) or "").lower(), 1)
    result = int(round(float(match.group(1)) * multiplier))
    if result <= 0:
        raise argparse.ArgumentTypeError("Budget must be greater than 0.")
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tokencut",
        description="Profile codebase token weight, LLM context budgets, and input costs.",
    )
    parser.add_argument("paths", nargs="*", default=[], help="Directories/files to scan (default: '.', '-' for stdin).")
    parser.add_argument("--diff", dest="diff_ref", metavar="REF", help="Profile only files added or modified compared to git REF (e.g. main, HEAD~1).")
    parser.add_argument("--budget", type=parse_budget, metavar="N", help="Token cap (supports k/m, e.g. 128k); exits 1 if exceeded.")
    parser.add_argument("--top", type=int, default=15, metavar="N", help="Heaviest files to show (default: 15).")
    parser.add_argument("--ext", action="append", default=[], metavar="EXT", help="Filter extensions, comma-separated or repeatable (e.g. .py,.ts).")
    parser.add_argument("--ignore", action="append", default=[], metavar="PATTERN", help="Additional gitignore-style exclusion pattern (repeatable).")
    parser.add_argument("--no-gitignore", action="store_true", help="Do not load .gitignore rules when walking directories.")
    parser.add_argument("--suggest-ignore", action="store_true", help="Suggest .llmignore rules for heavy non-code bloat.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON instead of a terminal report.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color output (also honors NO_COLOR).")
    parser.add_argument("--mcp", action="store_true", help="Run as a zero-dependency MCP stdio server (tokencut_scan, tokencut_text).")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _should_read_stdin(paths: list[str]) -> bool:
    if paths == ["-"]:
        return True
    if paths:
        return False
    try:
        if sys.stdin.isatty():
            return False
        st = os.fstat(sys.stdin.fileno())
        return stat.S_ISFIFO(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_size > 0)
    except (OSError, ValueError, AttributeError):
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.mcp:
        return serve_stdio()
    if args.top < 1:
        parser.error("--top must be at least 1.")

    paths = list(args.paths)
    try:
        if args.diff_ref:
            if paths == ["-"]:
                parser.error("--diff cannot be combined with stdin ('-').")
            result = scan_git_diff(
                args.diff_ref,
                paths=paths or ["."],
                extensions=args.ext or None,
                ignore_patterns=args.ignore,
                use_gitignore=not args.no_gitignore,
            )
        elif _should_read_stdin(paths):
            result = scan_text(sys.stdin.read(), label="<stdin>")
        else:
            result = scan_paths(
                paths or ["."],
                extensions=args.ext or None,
                ignore_patterns=args.ignore,
                use_gitignore=not args.no_gitignore,
            )
    except (FileNotFoundError, GitDiffError) as exc:
        print(f"tokencut: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        output = render_json(result, top_n=args.top, budget=args.budget, show_suggest_ignore=args.suggest_ignore)
    else:
        output = render_report(
            result,
            top_n=args.top,
            budget=args.budget,
            show_suggest_ignore=args.suggest_ignore,
            no_color=args.no_color,
        )

    sys.stdout.write(output)
    return 1 if (args.budget is not None and result.total_tokens > args.budget) else 0


if __name__ == "__main__":
    raise SystemExit(main())
