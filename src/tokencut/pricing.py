"""Input token cost and context window utilization across popular LLMs."""

from __future__ import annotations

from dataclasses import dataclass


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


# Reference standard API input pricing (USD per 1M input tokens) and context windows.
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
    results: list[ModelCost] = []
    for spec in MODEL_PRICING:
        usd = (total_tokens / 1_000_000.0) * spec.input_per_million_usd
        pct = (total_tokens / spec.context_window) * 100.0 if spec.context_window else 0.0
        results.append(
            ModelCost(
                name=spec.name,
                input_per_million_usd=spec.input_per_million_usd,
                context_window=spec.context_window,
                estimated_usd=usd,
                context_pct=pct,
                fits=total_tokens <= spec.context_window,
            )
        )
    return results
