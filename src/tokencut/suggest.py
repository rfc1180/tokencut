"""Suggest .llmignore / prompt-exclusion rules for noisy, high-token non-code files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .scanner import FileStat

LOCKFILES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "bun.lock",
        "cargo.lock",
        "poetry.lock",
        "pdm.lock",
        "uv.lock",
        "pipfile.lock",
        "gemfile.lock",
        "composer.lock",
        "go.sum",
        "flake.lock",
        "mix.lock",
        "pubspec.lock",
        "packages.lock.json",
    }
)

NOISY_DIRS: frozenset[str] = frozenset(
    {
        "fixtures",
        "__snapshots__",
        "snapshots",
        "testdata",
        "generated",
        "__generated__",
        "coverage",
        "migrations",
        "storybook-static",
    }
)

DATA_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".csv",
        ".tsv",
        ".jsonl",
        ".ndjson",
        ".sql",
        ".log",
        ".svg",
        ".snap",
        ".map",
    }
)


@dataclass(frozen=True)
class IgnoreSuggestion:
    pattern: str
    reason: str
    tokens: int
    file_count: int
    share_pct: float


def _classify_file(file_stat: FileStat) -> tuple[str, str] | None:
    """Return `(ignore_pattern, reason)` if `file_stat` looks like noisy non-code bloat."""
    p = PurePosixPath(file_stat.path)
    name = p.name
    lower_name = name.lower()
    suffix = p.suffix.lower()

    if lower_name in LOCKFILES:
        return (name, "lockfile")

    if lower_name.endswith(".min.js") or lower_name.endswith(".bundle.js") or lower_name.endswith(".chunk.js"):
        return ("*.min.js" if lower_name.endswith(".min.js") else f"*{name[name.find('.'):]}", "minified/bundled JS")
    if lower_name.endswith(".min.css"):
        return ("*.min.css", "minified CSS")
    if lower_name.endswith(".map"):
        return ("*.map", "source map")
    if lower_name.endswith(".pb.go") or lower_name.endswith("_pb2.py") or lower_name.endswith(".generated.ts"):
        suffix_pat = "*.pb.go" if lower_name.endswith(".pb.go") else ("*_pb2.py" if lower_name.endswith("_pb2.py") else "*.generated.ts")
        return (suffix_pat, "generated code")

    parts = p.parts[:-1]
    for idx, part in enumerate(parts):
        if part.lower() in NOISY_DIRS:
            rel_dir = "/".join(parts[: idx + 1]) + "/"
            return (rel_dir, f"{part} directory")

    if suffix in DATA_EXTENSIONS:
        return (f"*{suffix}", f"data/asset ({suffix})")

    # Detect minified single-line or extremely wide non-code files (e.g. dumped JSON)
    if file_stat.tokens >= 500 and file_stat.lines > 0:
        avg_bytes_per_line = file_stat.size_bytes / file_stat.lines
        if avg_bytes_per_line >= 400:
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
        if prev is None:
            buckets[pattern] = (reason, f.tokens, 1)
        else:
            buckets[pattern] = (prev[0], prev[1] + f.tokens, prev[2] + 1)

    suggestions = [
        IgnoreSuggestion(
            pattern=pat,
            reason=reason,
            tokens=toks,
            file_count=count,
            share_pct=(toks / total_tokens) * 100.0,
        )
        for pat, (reason, toks, count) in buckets.items()
        if toks > 0
    ]
    suggestions.sort(key=lambda s: (-s.tokens, s.pattern))
    return suggestions[:max_suggestions]
