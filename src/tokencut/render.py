"""Terminal and JSON rendering for tokencut."""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from .pricing import ModelCost, estimate_costs
from .scanner import FileStat, ScanResult
from .suggest import IgnoreSuggestion, suggest_ignores


def _use_color(no_color: bool) -> bool:
    if no_color or os.environ.get("NO_COLOR") is not None:
        return False
    return sys.stdout.isatty()


class _Palette:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self.wrap("1", text)

    def dim(self, text: str) -> str:
        return self.wrap("2", text)

    def cyan(self, text: str) -> str:
        return self.wrap("36", text)

    def green(self, text: str) -> str:
        return self.wrap("32", text)

    def yellow(self, text: str) -> str:
        return self.wrap("33", text)

    def red(self, text: str) -> str:
        return self.wrap("31", text)


def format_int(n: int) -> str:
    return f"{n:,}"


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    size_f = float(size)
    for unit in ("KB", "MB", "GB"):
        size_f /= 1024.0
        if size_f < 1024.0 or unit == "GB":
            return f"{size_f:.1f} {unit}"
    return f"{size_f:.1f} GB"


def format_usd(amount: float) -> str:
    if amount == 0:
        return "$0.0000"
    if amount < 0.01:
        return f"${amount:.4f}"
    if amount < 1.0:
        return f"${amount:.3f}"
    return f"${amount:.2f}"


def format_ctx(ctx: int) -> str:
    if ctx >= 1_000_000:
        val = ctx / 1_000_000
        return f"{val:g}M"
    return f"{ctx // 1000}K"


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

    # Separate top-level directories (depth 1, plus "." for root files).
    top_dirs: list[tuple[str, int]] = []
    children_map: dict[str, list[tuple[str, int]]] = {}

    for key, toks in dir_tokens.items():
        if key == ".":
            top_dirs.append((".", toks))
            continue
        depth = key.count("/") + 1
        if depth == 1:
            top_dirs.append((key, toks))
        elif depth <= max_depth:
            parent = key.rsplit("/", 1)[0]
            children_map.setdefault(parent, []).append((key, toks))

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
            sub_name = c_key.rsplit("/", 1)[-1] + "/"
            rows.append((f"  {branch}{sub_name}", c_toks, (c_toks / total_tokens) * 100.0))

    return rows


def render_report(
    result: ScanResult,
    *,
    top_n: int = 15,
    budget: int | None = None,
    show_suggest_ignore: bool = False,
    no_color: bool = False,
) -> str:
    """Render a clean human-readable terminal report."""
    pal = _Palette(_use_color(no_color))
    lines: list[str] = []

    # Header
    title = pal.bold("tokencut")
    root_str = pal.cyan(result.root)
    lines.append(f"{title}  {root_str}")

    summary_parts = [
        f"{pal.bold(format_int(result.total_tokens))} tokens",
        f"{format_int(len(result.files))} files",
        f"{format_int(result.total_lines)} lines",
        format_bytes(result.total_bytes),
    ]
    lines.append("Summary: " + " · ".join(summary_parts))

    skipped_parts: list[str] = []
    if result.skipped_binary:
        skipped_parts.append(f"{result.skipped_binary} binary")
    if result.skipped_large:
        skipped_parts.append(f"{result.skipped_large} >10MB")
    if skipped_parts:
        lines.append(pal.dim("Skipped: " + ", ".join(skipped_parts)))

    # Budget verdict
    if budget is not None:
        pct = (result.total_tokens / budget * 100.0) if budget > 0 else 100.0
        if result.total_tokens <= budget:
            remaining = budget - result.total_tokens
            badge = pal.green("PASS")
            lines.append(
                f"Budget:  {badge}  {format_int(result.total_tokens)} / {format_int(budget)} "
                f"({pct:.1f}%, {format_int(remaining)} remaining)"
            )
        else:
            over = result.total_tokens - budget
            badge = pal.red("FAIL")
            lines.append(
                f"Budget:  {badge}  {format_int(result.total_tokens)} / {format_int(budget)} "
                f"({pct:.1f}%, +{format_int(over)} over budget)"
            )

    if not result.files:
        lines.append("")
        lines.append(pal.yellow("No matching text files found."))
        return "\n".join(lines) + "\n"

    # Directory tree breakdown (only when scanning multiple files or directories)
    tree_rows = _build_dir_tree_rows(result.dir_tokens, result.total_tokens)
    if len(tree_rows) > 1 or (len(tree_rows) == 1 and tree_rows[0][0] != "(root files)"):
        lines.append("")
        lines.append(pal.bold("Directories"))
        name_w = min(34, max(len(r[0]) for r in tree_rows))
        for label, toks, share in tree_rows:
            bar = pal.cyan(_bar(share / 100.0, width=16))
            disp = label if len(label) <= name_w else label[: name_w - 1] + "…"
            lines.append(f"  {disp:<{name_w}}  {bar}  {format_int(toks):>10}  {share:5.1f}%")

    # Top N heaviest files
    sorted_files: list[FileStat] = result.sorted_files()
    top_files = sorted_files[: max(1, top_n)]
    lines.append("")
    header_label = f"Top {len(top_files)} files" if len(sorted_files) > len(top_files) else "Files"
    lines.append(pal.bold(header_label))
    for f in top_files:
        share = (f.tokens / result.total_tokens * 100.0) if result.total_tokens else 0.0
        bar = pal.cyan(_bar(share / 100.0, width=12))
        lines.append(
            f"  {bar}  {format_int(f.tokens):>10}  {share:5.1f}%  {format_int(f.lines):>6}L  {f.path}"
        )

    # Model input cost table
    costs: list[ModelCost] = estimate_costs(result.total_tokens)
    lines.append("")
    lines.append(pal.bold("Estimated input cost (single pass)"))
    lines.append(
        pal.dim(f"  {'Model':<18}  {'Window':>6}  {'Fill':>7}  {'Est. Cost':>9}  Status")
    )
    for c in costs:
        status = pal.green("fits") if c.fits else pal.red("overflow")
        lines.append(
            f"  {c.name:<18}  {format_ctx(c.context_window):>6}  {c.context_pct:6.1f}%  "
            f"{format_usd(c.estimated_usd):>9}  {status}"
        )

    # Suggested .llmignore rules
    if show_suggest_ignore:
        suggestions: list[IgnoreSuggestion] = suggest_ignores(result.files, result.total_tokens)
        lines.append("")
        lines.append(pal.bold("Suggested .llmignore rules"))
        if not suggestions:
            lines.append(pal.dim("  No obvious non-code bloat detected (lockfiles, bundles, fixtures, etc.)."))
        else:
            total_saved = sum(s.tokens for s in suggestions)
            saved_pct = (total_saved / result.total_tokens * 100.0) if result.total_tokens else 0.0
            pat_w = max(len(s.pattern) for s in suggestions)
            for s in suggestions:
                lines.append(
                    f"  {s.pattern:<{pat_w}}  # -{format_int(s.tokens)} tokens "
                    f"({s.share_pct:.1f}%, {s.file_count} file{'s' if s.file_count != 1 else ''}: {s.reason})"
                )
            lines.append(
                pal.green(
                    f"  Potential savings: -{format_int(total_saved)} tokens ({saved_pct:.1f}% of context)"
                )
            )

    return "\n".join(lines) + "\n"


def render_json(
    result: ScanResult,
    *,
    top_n: int = 15,
    budget: int | None = None,
    show_suggest_ignore: bool = False,
) -> str:
    """Render machine-readable JSON output."""
    sorted_files = result.sorted_files()
    costs = estimate_costs(result.total_tokens)

    payload: dict[str, Any] = {
        "root": result.root,
        "summary": {
            "files": len(result.files),
            "tokens": result.total_tokens,
            "lines": result.total_lines,
            "bytes": result.total_bytes,
            "skipped_binary": result.skipped_binary,
            "skipped_ignored": result.skipped_ignored,
            "skipped_large": result.skipped_large,
        },
        "directories": [
            {
                "path": path,
                "tokens": toks,
                "share_pct": round((toks / result.total_tokens) * 100.0, 2) if result.total_tokens else 0.0,
            }
            for path, toks in sorted(result.dir_tokens.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "top_files": [
            {
                "path": f.path,
                "tokens": f.tokens,
                "share_pct": round((f.tokens / result.total_tokens) * 100.0, 2) if result.total_tokens else 0.0,
                "lines": f.lines,
                "bytes": f.size_bytes,
                "ext": f.ext,
            }
            for f in sorted_files[: max(1, top_n)]
        ],
        "models": [
            {
                "name": c.name,
                "context_window": c.context_window,
                "input_per_million_usd": c.input_per_million_usd,
                "estimated_usd": round(c.estimated_usd, 6),
                "context_pct": round(c.context_pct, 2),
                "fits": c.fits,
            }
            for c in costs
        ],
    }

    if budget is not None:
        payload["budget"] = {
            "limit": budget,
            "exceeded": result.total_tokens > budget,
            "delta": result.total_tokens - budget,
            "utilization_pct": round((result.total_tokens / budget) * 100.0, 2) if budget > 0 else 100.0,
        }

    if show_suggest_ignore:
        suggestions = suggest_ignores(result.files, result.total_tokens)
        payload["suggest_ignore"] = [
            {
                "pattern": s.pattern,
                "reason": s.reason,
                "tokens": s.tokens,
                "files": s.file_count,
                "share_pct": round(s.share_pct, 2),
            }
            for s in suggestions
        ]

    return json.dumps(payload, indent=2) + "\n"
