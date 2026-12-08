"""Token estimation, ignore matching, binary detection, and filesystem scanning."""

from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap per file

# --- Token estimator (calibrated for cl100k_base / o200k_base) ---

_TOKEN_RE = re.compile(
    r"'(?:[sdmtSDMT]|ll|ve|re|LL|VE|RE)"
    r"| ?[A-Za-z_][A-Za-z0-9_]*"
    r"| ?[0-9]{1,3}"
    r"| ?[^\x00-\x7F]+"
    r"|\r?\n[ \t]*"
    r"|[ \t]{2,}"
    r"| ?[^\sA-Za-z0-9_\x00-\x7F]+"
)

_MERGED_OPS = frozenset(
    "== != <= >= === !== -> => :: && || ++ -- += -= *= /= ** // /* */ ... := << >> ?? ?. "
    "() [] {} (): (), ); }; ], ), \": \", ': ', </ />".split()
)

_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")


def _estimate_non_ascii(piece: str) -> int:
    tokens = 0.0
    for ch in piece:
        cp = ord(ch)
        if cp <= 0x7F:
            continue
        if (
            0x4E00 <= cp <= 0x9FFF
            or 0x3400 <= cp <= 0x4DBF
            or 0x3040 <= cp <= 0x30FF
            or 0xAC00 <= cp <= 0xD7AF
            or 0xF900 <= cp <= 0xFAFF
        ):
            tokens += 0.72
        elif 0x0400 <= cp <= 0x052F:
            tokens += 0.48
        elif cp > 0xFFFF:
            tokens += 2.0
        else:
            tokens += 0.55
    return max(1, math.ceil(tokens))


def _estimate_ascii_ident(piece: str) -> int:
    core = piece.lstrip(" ")
    if not core:
        return 1
    if "_" not in core and len(core) <= 8 and (core.islower() or core.istitle() or core.isupper()):
        return 1

    parts = [p for p in core.split("_") if p]
    if not parts:
        return max(1, math.ceil(len(core) / 4))

    total = 0
    for part in parts:
        subparts = _CAMEL_SPLIT_RE.findall(part)
        if not subparts:
            total += max(1, math.ceil(len(part) / 5))
            continue
        for sp in subparts:
            total += 1 if len(sp) <= 8 else math.ceil(len(sp) / 5.5)

    underscores = core.count("_")
    if underscores > len(parts):
        total += math.ceil((underscores - len(parts)) / 2)
    return max(1, total)


def _estimate_punct(piece: str) -> int:
    core = piece.lstrip(" ")
    if len(core) <= 1 or core in _MERGED_OPS:
        return 1
    if len(core) <= 3:
        return 1 if len(set(core)) == 1 else 2
    return math.ceil(len(core) / 2.2)


def _estimate_whitespace(piece: str) -> int:
    if "\n" in piece:
        indent = len(piece) - piece.rfind("\n") - 1
        return 1 + (indent // 4)
    return max(1, math.ceil(len(piece) / 4))


def estimate_tokens(text: str) -> int:
    """Estimate LLM token count for `text` (calibrated for cl100k/o200k)."""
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
        if (first == "'" and len(stripped) <= 3) or first.isdigit():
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
    return estimate_tokens(data.decode("utf-8", errors="replace")) if data else 0


# --- Ignore rules (.gitignore, defaults, CLI --ignore) and binary detection ---

DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset(
    {
        ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env",
        ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache", "dist", "build",
        ".next", ".nuxt", ".svelte-kit", "target", "vendor", ".idea", ".vscode", ".terraform",
    }
)

DEFAULT_IGNORE_FILES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db"})

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tiff", ".tif", ".heic", ".avif",
        ".pdf", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".whl",
        ".woff", ".woff2", ".ttf", ".otf", ".eot",
        ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".webm",
        ".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".exe", ".bin", ".o", ".a", ".lib",
        ".class", ".wasm", ".sqlite", ".sqlite3", ".db", ".parquet", ".feather", ".arrow",
        ".h5", ".hdf5", ".pkl", ".pickle", ".npy", ".npz", ".pt", ".pth", ".onnx", ".safetensors",
        ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    }
)

_TEXT_CONTROLS = frozenset({9, 10, 12, 13, 27})


def is_binary_bytes(sample: bytes) -> bool:
    """Heuristically detect whether a byte sample represents a binary file."""
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    non_text = sum(1 for b in sample if b < 32 and b not in _TEXT_CONTROLS)
    return (non_text / len(sample)) > 0.15


def is_binary_path(path: Path) -> bool:
    """Fast extension check before opening a file."""
    return path.suffix.lower() in BINARY_EXTENSIONS


def _glob_to_regex(pattern: str) -> str:
    """Convert a gitignore-style glob pattern to a regex string."""
    i, n = 0, len(pattern)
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
        if "/" in self.raw.strip("/"):
            return bool(self.regex.fullmatch(target) or self.regex.search("/" + target))
        return bool(self.regex.fullmatch(target.rsplit("/", 1)[-1]))


def compile_rule(line: str, base_rel: str = "") -> IgnoreRule | None:
    """Compile a single gitignore-style rule line."""
    stripped = line.rstrip("\r\n").strip()
    if not stripped or stripped.startswith("#"):
        return None

    negated = stripped.startswith("!")
    if negated:
        pattern = stripped[1:]
    elif stripped.startswith((r"\#", r"\!")):
        pattern = stripped[1:]
    else:
        pattern = stripped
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
        anchored = True

    return IgnoreRule(
        raw=stripped,
        negated=negated,
        dir_only=dir_only,
        anchored=anchored,
        base_rel=base_rel,
        regex=re.compile(_glob_to_regex(pattern)),
    )


class IgnoreMatcher:
    """Evaluates layered ignore rules (defaults, .gitignore files, and CLI --ignore)."""

    def __init__(self, extra_patterns: Iterable[str] = (), use_defaults: bool = True) -> None:
        self.use_defaults = use_defaults
        self._rules: list[IgnoreRule] = []
        self._cli_rules = [r for p in extra_patterns if (r := compile_rule(p)) is not None]

    def load_gitignore(self, gitignore_path: Path, base_rel: str = "") -> None:
        """Load rules from a .gitignore file scoped to `base_rel`."""
        try:
            content = gitignore_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        for line in content.splitlines():
            if (rule := compile_rule(line, base_rel=base_rel)) is not None:
                self._rules.append(rule)

    def is_ignored(self, rel_posix: str, is_dir: bool = False) -> bool:
        """Return True if `rel_posix` (relative to scan root) should be skipped."""
        name = rel_posix.rsplit("/", 1)[-1]
        if self.use_defaults:
            if (is_dir and name in DEFAULT_IGNORE_DIRS) or (not is_dir and name in DEFAULT_IGNORE_FILES):
                return True

        ignored = False
        for rule in (*self._rules, *self._cli_rules):
            if rule.matches(rel_posix, is_dir=is_dir):
                ignored = not rule.negated
        return ignored


# --- Filesystem and stdin scanner ---

@dataclass(frozen=True)
class FileStat:
    path: str
    size_bytes: int
    lines: int
    tokens: int
    ext: str


@dataclass
class ScanResult:
    root: str
    files: list[FileStat] = field(default_factory=list)
    total_tokens: int = 0
    total_bytes: int = 0
    total_lines: int = 0
    skipped_binary: int = 0
    skipped_ignored: int = 0
    skipped_large: int = 0
    dir_tokens: dict[str, int] = field(default_factory=dict)

    def sorted_files(self) -> list[FileStat]:
        return sorted(self.files, key=lambda f: (-f.tokens, f.path))


def _normalize_exts(extensions: Iterable[str] | None) -> frozenset[str] | None:
    if not extensions:
        return None
    normalized = {
        ext if ext.startswith(".") else f".{ext}"
        for item in extensions
        for part in item.split(",")
        if (ext := part.strip().lower())
    }
    return frozenset(normalized) or None


def _read_text_file(path: Path, max_file_bytes: int) -> tuple[str | None, int, str | None]:
    try:
        size = path.stat().st_size
    except OSError:
        return (None, 0, "ignored")
    if size > max_file_bytes:
        return (None, size, "large")
    if is_binary_path(path):
        return (None, size, "binary")
    if size == 0:
        return ("", 0, None)
    try:
        with path.open("rb") as fh:
            head = fh.read(8192)
            if is_binary_bytes(head):
                return (None, size, "binary")
            raw = head + fh.read()
    except OSError:
        return (None, size, "ignored")
    return (raw.decode("utf-8", errors="replace"), size, None)


def _record_file(result: ScanResult, rel_posix: str, text: str, size_bytes: int) -> None:
    tokens = estimate_tokens(text)
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    ext = Path(rel_posix).suffix.lower() or "(no ext)"
    result.files.append(FileStat(rel_posix, size_bytes, lines, tokens, ext))
    result.total_tokens += tokens
    result.total_bytes += size_bytes
    result.total_lines += lines

    parts = rel_posix.split("/")
    if len(parts) == 1:
        result.dir_tokens["."] = result.dir_tokens.get(".", 0) + tokens
    else:
        for depth in range(1, len(parts)):
            dir_key = "/".join(parts[:depth])
            result.dir_tokens[dir_key] = result.dir_tokens.get(dir_key, 0) + tokens


def _try_record_file(result: ScanResult, path: Path, display_rel: str, max_file_bytes: int) -> None:
    text, size_bytes, skip = _read_text_file(path, max_file_bytes=max_file_bytes)
    if skip == "binary":
        result.skipped_binary += 1
    elif skip == "large":
        result.skipped_large += 1
    elif skip is not None or text is None:
        result.skipped_ignored += 1
    else:
        _record_file(result, display_rel, text, size_bytes)


def _scan_directory(
    root: Path,
    result: ScanResult,
    matcher: IgnoreMatcher,
    allowed_exts: frozenset[str] | None,
    use_gitignore: bool,
    max_file_bytes: int,
    prefix: str = "",
) -> None:
    root_resolved = root.resolve()
    if use_gitignore and (gi := root_resolved / ".gitignore").is_file():
        matcher.load_gitignore(gi, base_rel="")

    for dirpath, dirnames, filenames in os.walk(root_resolved, topdown=True):
        current = Path(dirpath)
        rel_dir = current.relative_to(root_resolved).as_posix()
        base_rel = "" if rel_dir == "." else rel_dir

        if use_gitignore and base_rel and (nested_gi := current / ".gitignore").is_file():
            matcher.load_gitignore(nested_gi, base_rel=base_rel)

        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            d_rel = f"{base_rel}/{d}" if base_rel else d
            if matcher.is_ignored(d_rel, is_dir=True):
                result.skipped_ignored += 1
            else:
                kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            f_rel = f"{base_rel}/{fname}" if base_rel else fname
            fpath = current / fname
            if matcher.is_ignored(f_rel, is_dir=False) or fpath.is_symlink():
                result.skipped_ignored += 1
                continue
            if allowed_exts is not None and fpath.suffix.lower() not in allowed_exts:
                continue
            display_rel = f"{prefix}/{f_rel}" if prefix else f_rel
            _try_record_file(result, fpath, display_rel, max_file_bytes)


def scan_text(text: str, label: str = "<stdin>") -> ScanResult:
    """Analyze raw text (e.g. from stdin)."""
    result = ScanResult(root=label)
    _record_file(result, label, text, len(text.encode("utf-8", errors="replace")))
    return result


class GitDiffError(RuntimeError):
    """Raised when resolving changed files via git diff fails."""


def _is_path_ignored(matcher: IgnoreMatcher, rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    for depth in range(1, len(parts)):
        if matcher.is_ignored("/".join(parts[:depth]), is_dir=True):
            return True
    return matcher.is_ignored(rel_posix, is_dir=False)


def _git_toplevel(repo_dir: Path) -> Path:
    """Resolve the git repository root containing `repo_dir`."""
    try:
        top_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitDiffError("git executable not found in PATH.") from exc

    if top_proc.returncode != 0:
        msg = top_proc.stderr.strip() or f"Not a git repository: {repo_dir}"
        raise GitDiffError(msg)

    return Path(top_proc.stdout.strip()).resolve()


def _git_changed_files(toplevel: Path, git_ref: str, pathspecs: list[str] | None = None) -> list[str]:
    """Return changed relative POSIX paths for files added/modified vs `git_ref`."""
    cmd = [
        "git",
        "-C",
        str(toplevel),
        "diff",
        "--name-only",
        "--diff-filter=ACMR",
        "-z",
        git_ref,
        "--",
    ]
    if pathspecs:
        cmd.extend(pathspecs)

    diff_proc = subprocess.run(cmd, capture_output=True, check=False)
    if diff_proc.returncode != 0:
        err = diff_proc.stderr.decode("utf-8", errors="replace").strip()
        raise GitDiffError(err or f"git diff failed for ref '{git_ref}'.")

    raw_entries = diff_proc.stdout.decode("utf-8", errors="replace").split("\0")
    return [entry for entry in raw_entries if entry]


def scan_git_diff(
    git_ref: str,
    paths: Iterable[str | Path] = (".",),
    *,
    extensions: Iterable[str] | None = None,
    ignore_patterns: Iterable[str] = (),
    use_gitignore: bool = True,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> ScanResult:
    """Scan only files added or modified compared to `git_ref`."""
    path_list = [Path(p) for p in paths] or [Path(".")]
    for target in path_list:
        if not target.exists():
            raise FileNotFoundError(f"Path not found: {target}")

    first = path_list[0].resolve()
    repo_probe = first if first.is_dir() else first.parent
    toplevel = _git_toplevel(repo_probe)

    pathspecs: list[str] = []
    for target in path_list:
        resolved = target.resolve()
        try:
            rel = resolved.relative_to(toplevel).as_posix()
        except ValueError as exc:
            raise GitDiffError(f"Path '{target}' is outside git repository '{toplevel}'.") from exc
        if rel != ".":
            pathspecs.append(rel)

    changed_files = _git_changed_files(toplevel, git_ref, pathspecs=pathspecs or None)

    root_label = str(path_list[0]) if len(path_list) == 1 else ", ".join(str(p) for p in path_list)
    result = ScanResult(root=f"{root_label} (diff {git_ref})")
    allowed_exts = _normalize_exts(extensions)

    matcher = IgnoreMatcher(extra_patterns=ignore_patterns, use_defaults=True)
    if use_gitignore and (gi := toplevel / ".gitignore").is_file():
        matcher.load_gitignore(gi, base_rel="")

    loaded_nested_gi: set[str] = set()
    for rel_posix in sorted(dict.fromkeys(changed_files)):
        fpath = toplevel / rel_posix
        if use_gitignore:
            parts = rel_posix.split("/")[:-1]
            for depth in range(1, len(parts) + 1):
                sub_rel = "/".join(parts[:depth])
                if sub_rel not in loaded_nested_gi:
                    loaded_nested_gi.add(sub_rel)
                    nested_gi = toplevel / sub_rel / ".gitignore"
                    if nested_gi.is_file():
                        matcher.load_gitignore(nested_gi, base_rel=sub_rel)

        if _is_path_ignored(matcher, rel_posix) or fpath.is_symlink():
            result.skipped_ignored += 1
            continue
        if not fpath.is_file():
            continue
        if allowed_exts is not None and fpath.suffix.lower() not in allowed_exts:
            continue
        _try_record_file(result, fpath, rel_posix, max_file_bytes)

    return result


def scan_paths(
    paths: Iterable[str | Path],
    *,
    extensions: Iterable[str] | None = None,
    ignore_patterns: Iterable[str] = (),
    use_gitignore: bool = True,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> ScanResult:
    """Scan one or more files or directories."""
    path_list = [Path(p) for p in paths] or [Path(".")]
    root_label = str(path_list[0]) if len(path_list) == 1 else ", ".join(str(p) for p in path_list)
    result = ScanResult(root=root_label)
    allowed_exts = _normalize_exts(extensions)
    multi = len(path_list) > 1

    for target in path_list:
        if not target.exists():
            raise FileNotFoundError(f"Path not found: {target}")
        if target.is_dir():
            matcher = IgnoreMatcher(extra_patterns=ignore_patterns, use_defaults=True)
            _scan_directory(
                root=target,
                result=result,
                matcher=matcher,
                allowed_exts=allowed_exts,
                use_gitignore=use_gitignore,
                max_file_bytes=max_file_bytes,
                prefix=target.name if multi else "",
            )
        elif allowed_exts is None or target.suffix.lower() in allowed_exts:
            _try_record_file(result, target, target.as_posix(), max_file_bytes)

    return result
