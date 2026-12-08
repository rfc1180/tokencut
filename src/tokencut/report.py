"""LLM pricing table, .llmignore suggestions, and terminal/JSON rendering."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from .core import FileStat, ScanResult

# --- LLM input pricing & context windows ---


@dataclass(frozen=True)
class ModelSpec:
    name: str
    input_per_million_usd: float
    context_window: int


@dataclass(frozen=True)
class ModelCost:
    name: str
    input_per_million_usd: float
    context_window: int
    estimated_usd: float
    context_pct: float
    fits: bool


MODEL_PRICING: tuple[ModelSpec, ...] = (
    ModelSpec("GPT-5", 1.25, 400_000),
    ModelSpec("Claude Sonnet 4", 3.00, 200_000),
    ModelSpec("Claude Opus 4", 15.00, 200_000),
    ModelSpec("Gemini 2.5 Pro", 1.25, 1_000_000),
    ModelSpec("Gemini 2.5 Flash", 0.15, 1_000_000),
    ModelSpec("Grok 3", 3.00, 131_072),
)


def estimate_costs(total_tokens: int) -> list[ModelCost]:
    """Compute estimated single-pass input cost and context share per model."""
    return [
        ModelCost(
            name=spec.name,
            input_per_million_usd=spec.input_per_million_usd,
            context_window=spec.context_window,
            estimated_usd=(total_tokens / 1_000_000.0) * spec.input_per_million_usd,
            context_pct=(total_tokens / spec.context_window) * 100.0 if spec.context_window else 0.0,
            fits=total_tokens <= spec.context_window,
        )
        for spec in MODEL_PRICING
    ]


# --- .llmignore suggestions ---

LOCKFILES: frozenset[str] = frozenset(
    {
        "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "bun.lock",
        "cargo.lock", "poetry.lock", "pdm.lock", "uv.lock", "pipfile.lock",
        "gemfile.lock", "composer.lock", "go.sum", "flake.lock", "mix.lock",
        "pubspec.lock", "packages.lock.json",
    }
)

NOISY_DIRS: frozenset[str] = frozenset(
    {
        "fixtures", "__snapshots__", "snapshots", "testdata", "generated",
        "__generated__", "coverage", "migrations", "storybook-static",
    }
)

DATA_EXTENSIONS: frozenset[str] = frozenset(
    {".csv", ".tsv", ".jsonl", ".ndjson", ".sql", ".log", ".svg", ".snap", ".map"}
)

_GENERATED_SUFFIXES: tuple[tuple[str, str, str], ...] = (
    (".min.js", "*.min.js", "minified/bundled JS"),
    (".bundle.js", "*.bundle.js", "minified/bundled JS"),
    (".chunk.js", "*.chunk.js", "minified/bundled JS"),
    (".min.css", "*.min.css", "minified CSS"),
    (".map", "*.map", "source map"),
    (".pb.go", "*.pb.go", "generated code"),
    ("_pb2.py", "*_pb2.py", "generated code"),
    (".generated.ts", "*.generated.ts", "generated code"),
)


@dataclass(frozen=True)
class IgnoreSuggestion:
    pattern: str
    reason: str
    tokens: int
    file_count: int
    share_pct: float


def _classify_file(file_stat: FileStat) -> tuple[str, str] | None:
    p = PurePosixPath(file_stat.path)
    name = p.name
    lower_name = name.lower()
    suffix = p.suffix.lower()

    if lower_name in LOCKFILES:
        return (name, "lockfile")

    for end, pat, reason in _GENERATED_SUFFIXES:
        if lower_name.endswith(end):
            return (pat, reason)

    parts = p.parts[:-1]
    for idx, part in enumerate(parts):
        if part.lower() in NOISY_DIRS:
            return ("/".join(parts[: idx + 1]) + "/", f"{part} directory")

    if suffix in DATA_EXTENSIONS:
        return (f"*{suffix}", f"data/asset ({suffix})")

    if file_stat.tokens >= 500 and file_stat.lines > 0 and (file_stat.size_bytes / file_stat.lines) >= 400:
        return (file_stat.path, "minified/single-line blob")

    return None


def suggest_ignores(
    files: list[FileStat],
    total_tokens: int,
    max_suggestions: int = 12,
) -> list[IgnoreSuggestion]:
    """Aggregate ignore rule suggestions sorted by descending token savings."""
    if not files or total_tokens <= 0:
        return []

    buckets: dict[str, tuple[str, int, int]] = {}
    for f in files:
        match = _classify_file(f)
        if match is None:
            continue
        pattern, reason = match
        prev = buckets.get(pattern)
        buckets[pattern] = (reason, f.tokens, 1) if prev is None else (prev[0], prev[1] + f.tokens, prev[2] + 1)

    suggestions = [
        IgnoreSuggestion(pat, reason, toks, count, (toks / total_tokens) * 100.0)
        for pat, (reason, toks, count) in buckets.items()
        if toks > 0
    ]
    suggestions.sort(key=lambda s: (-s.tokens, s.pattern))
    return suggestions[:max_suggestions]


# --- Terminal and JSON rendering ---

_ANSI = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}


def _style(enabled: bool):
    def paint(color: str, text: str) -> str:
        return f"\033[{_ANSI[color]}m{text}\033[0m" if enabled else text

    return paint


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    val = float(size)
    for unit in ("KB", "MB", "GB"):
        val /= 1024.0
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}"
    return f"{val:.1f} GB"


def format_usd(amount: float) -> str:
    if amount == 0:
        return "$0.0000"
    if amount < 0.01:
        return f"${amount:.4f}"
    if amount < 1.0:
        return f"${amount:.3f}"
    return f"${amount:.2f}"


def format_ctx(ctx: int) -> str:
    return f"{ctx / 1_000_000:g}M" if ctx >= 1_000_000 else f"{ctx // 1000}K"


def _bar(ratio: float, width: int = 16) -> str:
    clamped = max(0.0, min(1.0, ratio))
    filled = round(clamped * width)
    if clamped > 0 and filled == 0:
        filled = 1
    return "█" * filled + "░" * (width - filled)


def _build_dir_tree_rows(
    dir_tokens: dict[str, int],
    total_tokens: int,
    max_depth: int = 2,
    max_rows: int = 12,
) -> list[tuple[str, int, float]]:
    if not dir_tokens or total_tokens <= 0:
        return []

    top_dirs: list[tuple[str, int]] = []
    children_map: dict[str, list[tuple[str, int]]] = {}
    for key, toks in dir_tokens.items():
        if key == ".":
            top_dirs.append((".", toks))
        elif (depth := key.count("/") + 1) == 1:
            top_dirs.append((key, toks))
        elif depth <= max_depth:
            children_map.setdefault(key.rsplit("/", 1)[0], []).append((key, toks))

    top_dirs.sort(key=lambda item: (-item[1], item[0]))
    rows: list[tuple[str, int, float]] = []
    for d_key, d_toks in top_dirs:
        if len(rows) >= max_rows:
            break
        label = "(root files)" if d_key == "." else f"{d_key}/"
        rows.append((label, d_toks, (d_toks / total_tokens) * 100.0))
        sub = sorted(children_map.get(d_key, []), key=lambda item: (-item[1], item[0]))
        for idx, (c_key, c_toks) in enumerate(sub):
            if len(rows) >= max_rows:
                break
            branch = "└─ " if idx == len(sub) - 1 else "├─ "
            rows.append((f"  {branch}{c_key.rsplit('/', 1)[-1]}/", c_toks, (c_toks / total_tokens) * 100.0))
    return rows


def _use_color(no_color: bool) -> bool:
    """Honor --no-color, the NO_COLOR spec (non-empty disables color), and TTY detection."""
    if no_color:
        return False
    if os.environ.get("NO_COLOR", "") != "":
        return False
    return sys.stdout.isatty()


def render_report(
    result: ScanResult,
    *,
    top_n: int = 15,
    budget: int | None = None,
    show_suggest_ignore: bool = False,
    no_color: bool = False,
) -> str:
    """Render a human-readable terminal report."""
    color_on = _use_color(no_color)
    c = _style(color_on)
    lines = [
        f"{c('bold', 'tokencut')}  {c('cyan', result.root)}",
        "Summary: "
        + " · ".join(
            [
                f"{c('bold', f'{result.total_tokens:,}')} tokens",
                f"{len(result.files):,} files",
                f"{result.total_lines:,} lines",
                format_bytes(result.total_bytes),
            ]
        ),
    ]

    skipped = [
        *([] if not result.skipped_binary else [f"{result.skipped_binary} binary"]),
        *([] if not result.skipped_large else [f"{result.skipped_large} >10MB"]),
    ]
    if skipped:
        lines.append(c("dim", "Skipped: " + ", ".join(skipped)))

    if budget is not None:
        pct = (result.total_tokens / budget * 100.0) if budget > 0 else 100.0
        if result.total_tokens <= budget:
            lines.append(
                f"Budget:  {c('green', 'PASS')}  {result.total_tokens:,} / {budget:,} "
                f"({pct:.1f}%, {budget - result.total_tokens:,} remaining)"
            )
        else:
            lines.append(
                f"Budget:  {c('red', 'FAIL')}  {result.total_tokens:,} / {budget:,} "
                f"({pct:.1f}%, +{result.total_tokens - budget:,} over budget)"
            )

    if not result.files:
        lines.extend(["", c("yellow", "No matching text files found.")])
        return "\n".join(lines) + "\n"

    tree_rows = _build_dir_tree_rows(result.dir_tokens, result.total_tokens)
    if len(tree_rows) > 1 or (len(tree_rows) == 1 and tree_rows[0][0] != "(root files)"):
        lines.extend(["", c("bold", "Directories")])
        name_w = min(34, max(len(r[0]) for r in tree_rows))
        for label, toks, share in tree_rows:
            disp = label if len(label) <= name_w else label[: name_w - 1] + "…"
            lines.append(f"  {disp:<{name_w}}  {c('cyan', _bar(share / 100.0, 16))}  {toks:>10,}  {share:5.1f}%")

    sorted_files = result.sorted_files()
    top_files = sorted_files[: max(1, top_n)]
    header = f"Top {len(top_files)} files" if len(sorted_files) > len(top_files) else "Files"
    lines.extend(["", c("bold", header)])
    for f in top_files:
        share = (f.tokens / result.total_tokens * 100.0) if result.total_tokens else 0.0
        lines.append(
            f"  {c('cyan', _bar(share / 100.0, 12))}  {f.tokens:>10,}  {share:5.1f}%  {f.lines:>6,}L  {f.path}"
        )

    lines.extend(
        [
            "",
            c("bold", "Estimated input cost (single pass)"),
            c("dim", f"  {'Model':<18}  {'Window':>6}  {'Fill':>7}  {'Est. Cost':>9}  Status"),
        ]
    )
    for mc in estimate_costs(result.total_tokens):
        status = c("green", "fits") if mc.fits else c("red", "overflow")
        lines.append(
            f"  {mc.name:<18}  {format_ctx(mc.context_window):>6}  {mc.context_pct:6.1f}%  "
            f"{format_usd(mc.estimated_usd):>9}  {status}"
        )

    if show_suggest_ignore:
        suggestions = suggest_ignores(result.files, result.total_tokens)
        lines.extend(["", c("bold", "Suggested .llmignore rules")])
        if not suggestions:
            lines.append(c("dim", "  No obvious non-code bloat detected (lockfiles, bundles, fixtures, etc.)."))
        else:
            total_saved = sum(s.tokens for s in suggestions)
            saved_pct = (total_saved / result.total_tokens * 100.0) if result.total_tokens else 0.0
            pat_w = max(len(s.pattern) for s in suggestions)
            for s in suggestions:
                plural = "" if s.file_count == 1 else "s"
                lines.append(
                    f"  {s.pattern:<{pat_w}}  # -{s.tokens:,} tokens "
                    f"({s.share_pct:.1f}%, {s.file_count} file{plural}: {s.reason})"
                )
            lines.append(c("green", f"  Potential savings: -{total_saved:,} tokens ({saved_pct:.1f}% of context)"))

    return "\n".join(lines) + "\n"


def render_json(
    result: ScanResult,
    *,
    top_n: int = 15,
    budget: int | None = None,
    show_suggest_ignore: bool = False,
) -> str:
    """Render machine-readable JSON output."""
    total = result.total_tokens
    share = lambda n: round((n / total) * 100.0, 2) if total else 0.0
    payload: dict[str, Any] = {
        "root": result.root,
        "summary": {
            "files": len(result.files),
            "tokens": total,
            "lines": result.total_lines,
            "bytes": result.total_bytes,
            "skipped_binary": result.skipped_binary,
            "skipped_ignored": result.skipped_ignored,
            "skipped_large": result.skipped_large,
        },
        "directories": [
            {"path": path, "tokens": toks, "share_pct": share(toks)}
            for path, toks in sorted(result.dir_tokens.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "top_files": [
            {
                "path": f.path,
                "tokens": f.tokens,
                "share_pct": share(f.tokens),
                "lines": f.lines,
                "bytes": f.size_bytes,
                "ext": f.ext,
            }
            for f in result.sorted_files()[: max(1, top_n)]
        ],
        "models": [
            {
                "name": mc.name,
                "context_window": mc.context_window,
                "input_per_million_usd": mc.input_per_million_usd,
                "estimated_usd": round(mc.estimated_usd, 6),
                "context_pct": round(mc.context_pct, 2),
                "fits": mc.fits,
            }
            for mc in estimate_costs(total)
        ],
    }

    if budget is not None:
        payload["budget"] = {
            "limit": budget,
            "exceeded": total > budget,
            "delta": total - budget,
            "utilization_pct": round((total / budget) * 100.0, 2) if budget > 0 else 100.0,
        }

    if show_suggest_ignore:
        payload["suggest_ignore"] = [
            {
                "pattern": s.pattern,
                "reason": s.reason,
                "tokens": s.tokens,
                "files": s.file_count,
                "share_pct": round(s.share_pct, 2),
            }
            for s in suggest_ignores(result.files, total)
        ]

    return json.dumps(payload, indent=2) + "\n"
