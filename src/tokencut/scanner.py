"""Filesystem and stdin scanner for tokencut."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .estimator import estimate_tokens
from .ignore import IgnoreMatcher, is_binary_bytes, is_binary_path

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap per file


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
    normalized: set[str] = set()
    for item in extensions:
        for part in item.split(","):
            ext = part.strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = "." + ext
            normalized.add(ext)
    return frozenset(normalized) if normalized else None


def _read_text_file(path: Path, max_file_bytes: int) -> tuple[str | None, int, str | None]:
    """Read a text file, returning `(text, size_bytes, skip_reason)`."""
    try:
        st = path.stat()
    except OSError:
        return (None, 0, "ignored")

    size = st.st_size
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
            rest = fh.read()
    except OSError:
        return (None, size, "ignored")

    raw = head + rest
    return (raw.decode("utf-8", errors="replace"), size, None)


def _record_file(
    result: ScanResult,
    rel_posix: str,
    text: str,
    size_bytes: int,
) -> None:
    tokens = estimate_tokens(text)
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    ext = Path(rel_posix).suffix.lower() or "(no ext)"
    stat = FileStat(
        path=rel_posix,
        size_bytes=size_bytes,
        lines=lines,
        tokens=tokens,
        ext=ext,
    )
    result.files.append(stat)
    result.total_tokens += tokens
    result.total_bytes += size_bytes
    result.total_lines += lines

    # Roll up tokens into every parent directory (POSIX relative paths).
    parts = rel_posix.split("/")
    if len(parts) == 1:
        result.dir_tokens["."] = result.dir_tokens.get(".", 0) + tokens
    else:
        for depth in range(1, len(parts)):
            dir_key = "/".join(parts[:depth])
            result.dir_tokens[dir_key] = result.dir_tokens.get(dir_key, 0) + tokens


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
    if use_gitignore:
        gi = root_resolved / ".gitignore"
        if gi.is_file():
            matcher.load_gitignore(gi, base_rel="")

    for dirpath, dirnames, filenames in os.walk(root_resolved, topdown=True):
        current = Path(dirpath)
        rel_dir = current.relative_to(root_resolved).as_posix()
        base_rel = "" if rel_dir == "." else rel_dir

        if use_gitignore and base_rel:
            nested_gi = current / ".gitignore"
            if nested_gi.is_file():
                matcher.load_gitignore(nested_gi, base_rel=base_rel)

        # Prune ignored directories in-place so os.walk skips them completely.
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
            if matcher.is_ignored(f_rel, is_dir=False):
                result.skipped_ignored += 1
                continue

            fpath = current / fname
            if fpath.is_symlink():
                result.skipped_ignored += 1
                continue

            if allowed_exts is not None and fpath.suffix.lower() not in allowed_exts:
                continue

            text, size_bytes, skip = _read_text_file(fpath, max_file_bytes=max_file_bytes)
            if skip == "binary":
                result.skipped_binary += 1
                continue
            if skip == "large":
                result.skipped_large += 1
                continue
            if skip is not None or text is None:
                result.skipped_ignored += 1
                continue

            display_rel = f"{prefix}/{f_rel}" if prefix else f_rel
            _record_file(result, display_rel, text, size_bytes)


def scan_text(text: str, label: str = "<stdin>") -> ScanResult:
    """Analyze raw text (e.g. from stdin)."""
    result = ScanResult(root=label)
    data_len = len(text.encode("utf-8", errors="replace"))
    _record_file(result, label, text, data_len)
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
    path_list = [Path(p) for p in paths]
    if not path_list:
        path_list = [Path(".")]

    root_label = str(path_list[0]) if len(path_list) == 1 else ", ".join(str(p) for p in path_list)
    result = ScanResult(root=root_label)
    allowed_exts = _normalize_exts(extensions)
    multi = len(path_list) > 1

    for target in path_list:
        if not target.exists():
            raise FileNotFoundError(f"Path not found: {target}")
        if target.is_dir():
            matcher = IgnoreMatcher(extra_patterns=ignore_patterns, use_defaults=True)
            prefix = target.name if multi else ""
            _scan_directory(
                root=target,
                result=result,
                matcher=matcher,
                allowed_exts=allowed_exts,
                use_gitignore=use_gitignore,
                max_file_bytes=max_file_bytes,
                prefix=prefix,
            )
        else:
            if allowed_exts is not None and target.suffix.lower() not in allowed_exts:
                continue
            text, size_bytes, skip = _read_text_file(target, max_file_bytes=max_file_bytes)
            if skip == "binary":
                result.skipped_binary += 1
                continue
            if skip == "large":
                result.skipped_large += 1
                continue
            if skip is not None or text is None:
                result.skipped_ignored += 1
                continue
            _record_file(result, target.as_posix(), text, size_bytes)

    return result
