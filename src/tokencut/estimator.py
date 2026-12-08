"""Calibrated zero-dependency token estimator tracking cl100k/o200k BPE tokenizers."""

from __future__ import annotations

import math
import re

# Matches BPE-like pre-tokenization units:
# 1. Contractions ('s, 're, 've, 'll, 'd, 'm, 't)
# 2. ASCII word runs (with optional single leading space absorbed like BPE)
# 3. Digit runs (grouped in 1-3 digit BPE chunks)
# 4. Non-ASCII letter/symbol runs (CJK, Cyrillic, accented Latin, emoji, etc.)
# 5. Multi-line / indentation whitespace runs
# 6. Punctuation and code operator clusters
_TOKEN_RE = re.compile(
    r"""'(?:[sdmtSDMT]|ll|ve|re|LL|VE|RE)"""
    r"""| ?[A-Za-z_][A-Za-z0-9_]*"""
    r"""| ?[0-9]{1,3}"""
    r"""| ?[^\x00-\x7F]+"""
    r"""|\r?\n[ \t]*"""
    r"""|[ \t]{2,}"""
    r"""| ?[^\sA-Za-z0-9_\x00-\x7F]+""",
)

# Common multi-character code operators/delimiters that BPE merges into 1 token.
_MERGED_OPS = frozenset(
    {
        "==",
        "!=",
        "<=",
        ">=",
        "===",
        "!==",
        "->",
        "=>",
        "::",
        "&&",
        "||",
        "++",
        "--",
        "+=",
        "-=",
        "*=",
        "/=",
        "**",
        "//",
        "/*",
        "*/",
        "...",
        ":=",
        "<<",
        ">>",
        "??",
        "?.",
        "()",
        "[]",
        "{}",
        "():",
        "(),",
        ");",
        "};",
        "],",
        "),",
        "\":",
        "\",",
        "':",
        "',",
        "</",
        "/>",
    }
)

_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")


def _is_cjk(cp: int) -> bool:
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x3040 <= cp <= 0x30FF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_cyrillic(cp: int) -> bool:
    return 0x0400 <= cp <= 0x052F


def _estimate_non_ascii(piece: str) -> int:
    cjk = 0
    cyrillic = 0
    emoji_or_astral = 0
    other = 0
    for ch in piece:
        cp = ord(ch)
        if cp <= 0x7F:
            continue
        if _is_cjk(cp):
            cjk += 1
        elif _is_cyrillic(cp):
            cyrillic += 1
        elif cp > 0xFFFF:
            emoji_or_astral += 1
        else:
            other += 1

    tokens = 0.0
    if cjk:
        tokens += cjk * 0.72
    if cyrillic:
        tokens += cyrillic * 0.48
    if emoji_or_astral:
        tokens += emoji_or_astral * 2.0
    if other:
        tokens += other * 0.55
    return max(1, math.ceil(tokens))


def _estimate_ascii_ident(piece: str) -> int:
    core = piece.lstrip(" ")
    if not core:
        return 1

    # Short normal words are almost always 1 token in cl100k/o200k.
    if "_" not in core and len(core) <= 8:
        if core.islower() or core.istitle() or core.isupper():
            return 1

    # Split snake_case and camelCase identifiers into subword chunks.
    parts = [p for p in core.split("_") if p]
    underscores = core.count("_")
    if not parts:
        # Pure underscores like "___"
        return max(1, math.ceil(len(core) / 4))

    total = 0
    for part in parts:
        subparts = _CAMEL_SPLIT_RE.findall(part)
        if not subparts:
            total += max(1, math.ceil(len(part) / 5))
            continue
        for sp in subparts:
            if len(sp) <= 8:
                total += 1
            else:
                total += math.ceil(len(sp) / 5.5)

    # Leading/trailing/repeated underscores add marginal tokens beyond single-underscore merges.
    if underscores > len(parts):
        total += math.ceil((underscores - len(parts)) / 2)
    return max(1, total)


def _estimate_punct(piece: str) -> int:
    core = piece.lstrip(" ")
    if len(core) <= 1 or core in _MERGED_OPS:
        return 1
    if len(core) <= 3:
        # Common 2-3 char punctuation runs like `{"`, `"},`, `===` merge into 1-2 tokens.
        return 1 if len(set(core)) == 1 else 2
    return math.ceil(len(core) / 2.2)


def _estimate_whitespace(piece: str) -> int:
    if "\n" in piece:
        indent = len(piece) - piece.rfind("\n") - 1
        # BPE merges 2-4 spaces of indentation with newline into 1-2 tokens.
        return 1 + (indent // 4)
    # Horizontal whitespace run
    return max(1, math.ceil(len(piece) / 4))


def estimate_tokens(text: str) -> int:
    """Estimate the number of LLM tokens in `text` (calibrated for cl100k/o200k)."""
    if not text:
        return 0

    total = 0
    for match in _TOKEN_RE.finditer(text):
        piece = match.group(0)
        ch0 = piece[0]

        if ch0 in ("\n", "\r", "\t") or (ch0 == " " and len(piece) >= 2 and piece[1] in (" ", "\t")):
            total += _estimate_whitespace(piece)
            continue

        stripped = piece[1:] if ch0 == " " else piece
        if not stripped:
            total += 1
            continue

        first = stripped[0]
        if first == "'" and len(stripped) <= 3:
            total += 1
        elif first.isdigit():
            total += 1
        elif ("A" <= first <= "Z") or ("a" <= first <= "z") or first == "_":
            total += _estimate_ascii_ident(piece)
        elif ord(first) > 0x7F:
            total += _estimate_non_ascii(piece)
        else:
            total += _estimate_punct(piece)

    return total


def estimate_bytes(data: bytes) -> int:
    """Estimate tokens for raw UTF-8 bytes."""
    if not data:
        return 0
    return estimate_tokens(data.decode("utf-8", errors="replace"))
