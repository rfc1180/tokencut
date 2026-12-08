from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tokencut.ignore import IgnoreMatcher, is_binary_bytes, is_binary_path


class TestIgnore(unittest.TestCase):
    def test_default_ignored_dirs_and_files(self) -> None:
        matcher = IgnoreMatcher()
        self.assertTrue(matcher.is_ignored("node_modules", is_dir=True))
        self.assertTrue(matcher.is_ignored(".git", is_dir=True))
        self.assertTrue(matcher.is_ignored("src/__pycache__", is_dir=True))
        self.assertTrue(matcher.is_ignored(".DS_Store", is_dir=False))
        self.assertFalse(matcher.is_ignored("src/app.py", is_dir=False))

    def test_gitignore_rules_negation_and_anchoring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gi = Path(tmp) / ".gitignore"
            gi.write_text(
                "\n".join(
                    [
                        "# comment",
                        "*.log",
                        "!important.log",
                        "logs/",
                        "/root_only.txt",
                        "docs/**/*.draft.md",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            matcher = IgnoreMatcher()
            matcher.load_gitignore(gi)

            self.assertTrue(matcher.is_ignored("app.log", is_dir=False))
            self.assertTrue(matcher.is_ignored("nested/debug.log", is_dir=False))
            self.assertFalse(matcher.is_ignored("important.log", is_dir=False))
            self.assertTrue(matcher.is_ignored("logs", is_dir=True))
            self.assertFalse(matcher.is_ignored("logs", is_dir=False))
            self.assertTrue(matcher.is_ignored("root_only.txt", is_dir=False))
            self.assertFalse(matcher.is_ignored("sub/root_only.txt", is_dir=False))
            self.assertTrue(matcher.is_ignored("docs/api/v1.draft.md", is_dir=False))
            self.assertFalse(matcher.is_ignored("docs/api/v1.md", is_dir=False))

    def test_cli_ignore_overrides(self) -> None:
        matcher = IgnoreMatcher(extra_patterns=["*.test.ts", "fixtures/"])
        self.assertTrue(matcher.is_ignored("src/auth.test.ts", is_dir=False))
        self.assertTrue(matcher.is_ignored("tests/fixtures", is_dir=True))
        self.assertFalse(matcher.is_ignored("src/auth.ts", is_dir=False))

    def test_binary_detection(self) -> None:
        self.assertTrue(is_binary_path(Path("logo.png")))
        self.assertTrue(is_binary_path(Path("archive.tar.gz")))
        self.assertFalse(is_binary_path(Path("main.py")))

        self.assertFalse(is_binary_bytes(b""))
        self.assertFalse(is_binary_bytes(b"print('hello world')\n"))
        self.assertTrue(is_binary_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00IHDR"))
        self.assertTrue(is_binary_bytes(bytes(range(1, 25)) * 10))


if __name__ == "__main__":
    unittest.main()
