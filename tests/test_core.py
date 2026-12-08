from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from tokencut import (
    MODEL_PRICING,
    FileStat,
    GitDiffError,
    IgnoreMatcher,
    estimate_bytes,
    estimate_costs,
    estimate_tokens,
    is_binary_bytes,
    is_binary_path,
    scan_git_diff,
    scan_paths,
    scan_text,
    suggest_ignores,
)


class TestEstimator(unittest.TestCase):
    def test_empty_inputs(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_bytes(b""), 0)

    def test_plain_english_prose(self) -> None:
        tokens = estimate_tokens("The quick brown fox jumps over the lazy dog.")
        self.assertGreaterEqual(tokens, 8)
        self.assertLessEqual(tokens, 13)

    def test_contractions_and_numbers(self) -> None:
        tokens = estimate_tokens("It's 2026 and we've processed 1234567 items.")
        self.assertGreaterEqual(tokens, 10)
        self.assertLessEqual(tokens, 16)

    def test_code_snippet(self) -> None:
        code = (
            "def compute_total_price(items: list[dict[str, float]]) -> float:\n"
            "    total = 0.0\n"
            "    for item in items:\n"
            "        total += item.get('price', 0.0) * item.get('qty', 1)\n"
            "    return round(total, 2)\n"
        )
        tokens = estimate_tokens(code)
        self.assertGreaterEqual(tokens, 35)
        self.assertLessEqual(tokens, 75)

    def test_camel_and_snake_case_split(self) -> None:
        self.assertEqual(estimate_tokens("hello"), 1)
        self.assertGreater(estimate_tokens("getUserAuthenticationTokenPayload"), 3)
        self.assertGreater(estimate_tokens("user_authentication_token_payload"), 3)

    def test_non_ascii_scripts(self) -> None:
        self.assertGreaterEqual(estimate_tokens("这是一个用于测试令牌计数器的句子"), 8)
        self.assertGreaterEqual(estimate_tokens("Привет мир, проверка оценки токенов"), 8)
        self.assertGreaterEqual(estimate_tokens("🚀🔥✨"), 4)

    def test_estimate_bytes_handles_invalid_utf8(self) -> None:
        self.assertGreaterEqual(estimate_bytes(b"hello world \xff\xfe"), 2)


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
            gi.write_text("# comment\n*.log\n!important.log\nlogs/\n/root_only.txt\ndocs/**/*.draft.md\n", encoding="utf-8")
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


class TestScanner(unittest.TestCase):
    def _create_sample_repo(self, root: Path) -> None:
        (root / ".gitignore").write_text("*.tmp\nignored_dir/\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("def main():\n    return 42\n", encoding="utf-8")
        (root / "src" / "utils.ts").write_text("export const add = (a: number, b: number) => a + b;\n", encoding="utf-8")
        (root / "README.md").write_text("# Sample Project\n\nSome documentation.\n", encoding="utf-8")
        (root / "scratch.tmp").write_text("should be ignored by gitignore\n", encoding="utf-8")
        (root / "ignored_dir").mkdir()
        (root / "ignored_dir" / "secret.py").write_text("x = 1\n", encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "pkg.js").write_text("console.log('skip');\n", encoding="utf-8")
        (root / "image.bin").write_bytes(b"\x00\x01\x02\x03binarydata")

    def test_scan_directory_respects_gitignore_and_skips_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)
            res = scan_paths([root])
            paths = {f.path for f in res.files}

            self.assertEqual(paths, {".gitignore", "src/main.py", "src/utils.ts", "README.md"})
            self.assertEqual(res.skipped_binary, 1)
            self.assertGreater(res.total_tokens, 0)
            self.assertIn("src", res.dir_tokens)

    def test_scan_with_extension_filter_and_no_gitignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)

            py_only = scan_paths([root], extensions=[".py"])
            self.assertEqual([f.path for f in py_only.files], ["src/main.py"])

            no_gi = scan_paths([root], extensions=["py,tmp"], use_gitignore=False)
            self.assertEqual({f.path for f in no_gi.files}, {"src/main.py", "scratch.tmp", "ignored_dir/secret.py"})

    def test_scan_single_file_and_missing_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "hello.py"
            target.write_text("print('hi')\n", encoding="utf-8")

            res = scan_paths([target])
            self.assertEqual(len(res.files), 1)
            self.assertGreater(res.total_tokens, 0)
            with self.assertRaises(FileNotFoundError):
                scan_paths([root / "does_not_exist.py"])

    def test_scan_skips_large_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.txt").write_text("a" * 2048, encoding="utf-8")
            res = scan_paths([root], max_file_bytes=512)
            self.assertEqual(len(res.files), 0)
            self.assertEqual(res.skipped_large, 1)

    def test_scan_text_stdin(self) -> None:
        res = scan_text("hello world\nsecond line\n")
        self.assertEqual(res.root, "<stdin>")
        self.assertEqual(len(res.files), 1)
        self.assertEqual(res.total_lines, 2)
        self.assertGreater(res.total_tokens, 0)


class TestPricingAndSuggest(unittest.TestCase):
    def test_pricing_calculations_and_overflow(self) -> None:
        costs = estimate_costs(250_000)
        self.assertEqual(len(costs), len(MODEL_PRICING))
        by_name = {c.name: c for c in costs}

        self.assertTrue(by_name["GPT-5"].fits)
        self.assertAlmostEqual(by_name["GPT-5"].estimated_usd, 0.3125, places=4)
        self.assertFalse(by_name["Claude Sonnet 4"].fits)
        self.assertFalse(by_name["Grok 3"].fits)
        self.assertTrue(by_name["Gemini 2.5 Pro"].fits)

    def test_suggest_ignores_detects_non_code_bloat(self) -> None:
        files = [
            FileStat("src/app.py", 4000, 120, 900, ".py"),
            FileStat("package-lock.json", 320_000, 8000, 85_000, ".json"),
            FileStat("web/static/vendor.min.js", 120_000, 1, 32_000, ".js"),
            FileStat("tests/fixtures/users.json", 40_000, 1200, 10_000, ".json"),
            FileStat("data/export.csv", 25_000, 500, 6_000, ".csv"),
            FileStat("data/blob.json", 60_000, 2, 15_000, ".json"),
        ]
        patterns = [s.pattern for s in suggest_ignores(files, sum(f.tokens for f in files))]

        self.assertEqual(patterns[0], "package-lock.json")
        self.assertIn("*.min.js", patterns)
        self.assertIn("tests/fixtures/", patterns)
        self.assertIn("*.csv", patterns)
        self.assertIn("data/blob.json", patterns)
        self.assertNotIn("src/app.py", patterns)

    def test_suggest_ignores_clean_codebase(self) -> None:
        files = [
            FileStat("src/app.py", 1200, 40, 300, ".py"),
            FileStat("README.md", 800, 25, 200, ".md"),
        ]
        self.assertEqual(suggest_ignores(files, 500), [])


class TestGitDiff(unittest.TestCase):
    def _git(self, root: Path, *args: str) -> None:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            self.fail(f"git {' '.join(args)} failed: {proc.stderr}")

    def _init_repo(self, root: Path) -> None:
        self._git(root, "init")
        self._git(root, "config", "user.name", "Test User")
        self._git(root, "config", "user.email", "test@example.com")
        (root / "src").mkdir()
        (root / "base.py").write_text("VALUE = 1\n", encoding="utf-8")
        (root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        (root / "obsolete.py").write_text("OLD = True\n", encoding="utf-8")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "initial")

    def test_scan_git_diff_only_changed_and_added_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init_repo(root)

            (root / "src" / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")
            (root / "src" / "feature.py").write_text("def feature(x):\n    return x * 2\n", encoding="utf-8")
            (root / "notes.md").write_text("# Release Notes\n\nAdded feature.\n", encoding="utf-8")
            (root / "obsolete.py").unlink()
            self._git(root, "add", "-A")
            self._git(root, "commit", "-m", "feature changes")

            res = scan_git_diff("HEAD~1", [root])
            self.assertEqual({f.path for f in res.files}, {"src/app.py", "src/feature.py", "notes.md"})
            self.assertIn("(diff HEAD~1)", res.root)
            self.assertGreater(res.total_tokens, 0)

    def test_scan_git_diff_respects_ext_ignore_and_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._init_repo(root)

            (root / "src" / "app.py").write_text("def run():\n    return 99\n", encoding="utf-8")
            (root / "src" / "helper.py").write_text("def helper():\n    return 'ok'\n", encoding="utf-8")
            (root / "notes.md").write_text("docs update\n", encoding="utf-8")
            self._git(root, "add", "-A")
            self._git(root, "commit", "-m", "update")

            py_only = scan_git_diff("HEAD~1", [root], extensions=[".py"])
            self.assertEqual({f.path for f in py_only.files}, {"src/app.py", "src/helper.py"})

            ignored = scan_git_diff("HEAD~1", [root], ignore_patterns=["*helper*"])
            self.assertEqual({f.path for f in ignored.files}, {"src/app.py", "notes.md"})

            sub_only = scan_git_diff("HEAD~1", [root / "src"])
            self.assertEqual({f.path for f in sub_only.files}, {"src/app.py", "src/helper.py"})

    def test_scan_git_diff_errors_on_invalid_ref_or_non_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(GitDiffError):
                scan_git_diff("HEAD", [root])

            self._init_repo(root)
            with self.assertRaises(GitDiffError):
                scan_git_diff("nonexistent-ref-12345", [root])


if __name__ == "__main__":
    unittest.main()
