"""tokencut — zero-dependency CLI to profile codebase token weight and LLM context budgets."""

from __future__ import annotations

__version__ = "0.2.0"

from .core import (
    FileStat,
    GitDiffError,
    IgnoreMatcher,
    ScanResult,
    estimate_bytes,
    estimate_tokens,
    is_binary_bytes,
    is_binary_path,
    scan_git_diff,
    scan_paths,
    scan_text,
)
from .report import (
    MODEL_PRICING,
    IgnoreSuggestion,
    ModelCost,
    estimate_costs,
    render_json,
    render_report,
    suggest_ignores,
)

__all__ = [
    "__version__",
    "FileStat",
    "GitDiffError",
    "IgnoreMatcher",
    "IgnoreSuggestion",
    "MODEL_PRICING",
    "ModelCost",
    "ScanResult",
    "estimate_bytes",
    "estimate_costs",
    "estimate_tokens",
    "is_binary_bytes",
    "is_binary_path",
    "render_json",
    "render_report",
    "scan_git_diff",
    "scan_paths",
    "scan_text",
    "suggest_ignores",
]
