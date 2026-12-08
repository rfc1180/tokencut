"""tokencut — zero-dependency CLI to profile codebase token weight and LLM context budgets."""

from __future__ import annotations

from .estimator import estimate_bytes, estimate_tokens
from .pricing import MODEL_PRICING, ModelCost, estimate_costs
from .scanner import FileStat, ScanResult, scan_paths, scan_text
from .suggest import IgnoreSuggestion, suggest_ignores

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "FileStat",
    "IgnoreSuggestion",
    "MODEL_PRICING",
    "ModelCost",
    "ScanResult",
    "estimate_bytes",
    "estimate_costs",
    "estimate_tokens",
    "scan_paths",
    "scan_text",
    "suggest_ignores",
]
