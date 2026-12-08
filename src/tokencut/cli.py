"""Command-line interface for tokencut."""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from typing import Sequence

from . import __version__
from .mcp_server import serve_stdio
from .render import render_json, render_report
from .scanner import scan_paths, scan_text

_BUDGET_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kKmM])?\s*$")


def parse_budget(value: str) -> int:
    """Parse a token budget integer with optional `k`/`m` suffix (e.g. `128k`, `1m`)."""
    match = _BUDGET_RE.match(value)
    if not match:
        raise argparse.ArgumentTypeError(
            f"Invalid budget '{value}'. Expected a positive integer or suffix like 128k / 1m."
        )
    num = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    multiplier = 1_000 if suffix == "k" else (1_000_000 if suffix == "m" else 1)
    result = int(round(num * multiplier))
    if result <= 0:
        raise argparse.ArgumentTypeError("Budget must be greater than 0.")
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tokencut",
        description="Profile codebase token weight, LLM context budgets, and input costs.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=[],
        help="Directories or files to scan (default: current directory, or '-' for stdin).",
    )
    parser.add_argument(
        "--budget",
        type=parse_budget,
        default=None,
        metavar="N",
        help="Maximum allowed tokens (supports k/m suffix, e.g. 128k). Exits with code 1 if exceeded.",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=15,
        metavar="N",
        help="Number of heaviest files to show (default: 15).",
    )
    parser.add_argument(
        "--ext",
        action="append",
        default=[],
        metavar="EXT",
        help="Filter by file extension(s), comma-separated or repeatable (e.g. --ext .py,.ts).",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="PATTERN",
        help="Additional gitignore-style pattern to exclude (repeatable).",
    )
    parser.add_argument(
        "--no-gitignore",
        action="store_true",
        help="Do not load .gitignore rules when scanning directories.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output structured JSON instead of a terminal table.",
    )
    parser.add_argument(
        "--suggest-ignore",
        action="store_true",
        help="Suggest .llmignore rules for the heaviest non-code files.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output.",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run tokencut as a zero-dependency MCP stdio server (exposes tokencut_scan and tokencut_text).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _should_read_stdin(paths: list[str]) -> bool:
    if paths == ["-"]:
        return True
    if paths:
        return False
    try:
        if sys.stdin.isatty():
            return False
        mode = os.fstat(sys.stdin.fileno()).st_mode
        if stat.S_ISFIFO(mode):
            return True
        if stat.S_ISREG(mode):
            return os.fstat(sys.stdin.fileno()).st_size > 0
    except (OSError, ValueError, AttributeError):
        return False
    return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.mcp:
        return serve_stdio()

    if args.top < 1:
        parser.error("--top must be at least 1.")

    paths = list(args.paths)
    read_stdin = _should_read_stdin(paths)

    try:
        if read_stdin:
            data = sys.stdin.read()
            result = scan_text(data, label="<stdin>")
        else:
            targets = paths if paths else ["."]
            result = scan_paths(
                targets,
                extensions=args.ext or None,
                ignore_patterns=args.ignore,
                use_gitignore=not args.no_gitignore,
            )
    except FileNotFoundError as exc:
        print(f"tokencut: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        output = render_json(
            result,
            top_n=args.top,
            budget=args.budget,
            show_suggest_ignore=args.suggest_ignore,
        )
    else:
        output = render_report(
            result,
            top_n=args.top,
            budget=args.budget,
            show_suggest_ignore=args.suggest_ignore,
            no_color=args.no_color,
        )

    sys.stdout.write(output)

    if args.budget is not None and result.total_tokens > args.budget:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
