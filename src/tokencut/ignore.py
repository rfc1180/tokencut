"""Ignore rules (.gitignore, custom patterns, default exclusions) and binary file detection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "env",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".cache",
        "dist",
        "build",
        ".next",
        ".nuxt",
        ".svelte-kit",
        "target",
        "vendor",
        ".idea",
        ".vscode",
        ".terraform",
    }
)

DEFAULT_IGNORE_FILES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        "Thumbs.db",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".tiff",
        ".tif",
        ".heic",
        ".avif",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".whl",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".mp3",
        ".wav",
        ".flac",
        ".ogg",
        ".m4a",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".webm",
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".o",
        ".a",
        ".lib",
        ".class",
        ".wasm",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".parquet",
        ".feather",
        ".arrow",
        ".h5",
        ".hdf5",
        ".pkl",
        ".pickle",
        ".npy",
        ".npz",
        ".pt",
        ".pth",
        ".onnx",
        ".safetensors",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
    }
)


def is_binary_bytes(sample: bytes) -> bool:
    """Heuristically detect whether a byte sample represents a binary file."""
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    # Check ratio of non-text control bytes (excluding tab, LF, CR, FF, ESC).
    text_controls = {9, 10, 12, 13, 27}
    non_text = sum(1 for b in sample if b < 32 and b not in text_controls)
    return (non_text / len(sample)) > 0.15


def is_binary_path(path: Path) -> bool:
    """Fast extension check before opening a file."""
    return path.suffix.lower() in BINARY_EXTENSIONS


def _glob_to_regex(pattern: str) -> str:
    """Convert a gitignore-style glob pattern to a regex string."""
    i = 0
    n = len(pattern)
    out: list[str] = []
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                content = pattern[i + 1 : j]
                if content.startswith("!"):
                    content = "^" + content[1:]
                out.append(f"[{content}]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return "".join(out)


@dataclass(frozen=True)
class IgnoreRule:
    raw: str
    negated: bool
    dir_only: bool
    anchored: bool
    base_rel: str
    regex: re.Pattern[str]

    def matches(self, rel_posix: str, is_dir: bool) -> bool:
        if self.dir_only and not is_dir:
            return False
        if self.base_rel:
            prefix = self.base_rel + "/"
            if not rel_posix.startswith(prefix):
                return False
            target = rel_posix[len(prefix) :]
        else:
            target = rel_posix

        if self.anchored:
            return bool(self.regex.fullmatch(target))

        # Unanchored pattern matches basename or any suffix path component.
        if "/" in self.raw.strip("/"):
            return bool(self.regex.fullmatch(target) or self.regex.search("/" + target))
        name = target.rsplit("/", 1)[-1]
        return bool(self.regex.fullmatch(name))


def compile_rule(line: str, base_rel: str = "") -> IgnoreRule | None:
    """Compile a single gitignore-style rule line."""
    raw = line.rstrip("\r\n")
    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        return None

    negated = False
    pattern = stripped
    if pattern.startswith("!"):
        negated = True
        pattern = pattern[1:]
    elif pattern.startswith(r"\#") or pattern.startswith(r"\!"):
        pattern = pattern[1:]

    if not pattern:
        return None

    dir_only = pattern.endswith("/")
    if dir_only:
        pattern = pattern.rstrip("/")
        if not pattern:
            return None

    anchored = pattern.startswith("/")
    if anchored:
        pattern = pattern.lstrip("/")
    elif "/" in pattern:
        # Per gitignore spec, a slash in the middle anchors relative to base_rel.
        anchored = True

    rx_body = _glob_to_regex(pattern)
    regex = re.compile(rx_body)
    return IgnoreRule(
        raw=stripped,
        negated=negated,
        dir_only=dir_only,
        anchored=anchored,
        base_rel=base_rel,
        regex=regex,
    )


class IgnoreMatcher:
    """Evaluates layered ignore rules (defaults, .gitignore files, and CLI --ignore)."""

    def __init__(
        self,
        extra_patterns: Iterable[str] = (),
        use_defaults: bool = True,
    ) -> None:
        self.use_defaults = use_defaults
        self._rules: list[IgnoreRule] = []
        self._cli_rules: list[IgnoreRule] = []
        for pat in extra_patterns:
            rule = compile_rule(pat)
            if rule is not None:
                self._cli_rules.append(rule)

    def load_gitignore(self, gitignore_path: Path, base_rel: str = "") -> None:
        """Load rules from a .gitignore file scoped to `base_rel`."""
        try:
            content = gitignore_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        for line in content.splitlines():
            rule = compile_rule(line, base_rel=base_rel)
            if rule is not None:
                self._rules.append(rule)

    def is_ignored(self, rel_posix: str, is_dir: bool = False) -> bool:
        """Return True if `rel_posix` (relative to scan root) should be skipped."""
        name = rel_posix.rsplit("/", 1)[-1]
        if self.use_defaults:
            if is_dir and name in DEFAULT_IGNORE_DIRS:
                return True
            if not is_dir and name in DEFAULT_IGNORE_FILES:
                return True

        ignored = False
        for rule in self._rules:
            if rule.matches(rel_posix, is_dir=is_dir):
                ignored = not rule.negated
        for rule in self._cli_rules:
            if rule.matches(rel_posix, is_dir=is_dir):
                ignored = not rule.negated
        return ignored
