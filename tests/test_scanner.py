from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tokencut.scanner import scan_paths, scan_text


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

            self.assertIn("src/main.py", paths)
            self.assertIn("src/utils.ts", paths)
            self.assertIn("README.md", paths)
            self.assertNotIn("scratch.tmp", paths)
            self.assertNotIn("ignored_dir/secret.py", paths)
            self.assertNotIn("node_modules/pkg.js", paths)
            self.assertNotIn("image.bin", paths)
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
            paths = {f.path for f in no_gi.files}
            self.assertEqual(paths, {"src/main.py", "scratch.tmp", "ignored_dir/secret.py"})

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
            big = root / "big.txt"
            big.write_text("a" * 2048, encoding="utf-8")
            res = scan_paths([root], max_file_bytes=512)
            self.assertEqual(len(res.files), 0)
            self.assertEqual(res.skipped_large, 1)

    def test_scan_text_stdin(self) -> None:
        res = scan_text("hello world\nsecond line\n")
        self.assertEqual(res.root, "<stdin>")
        self.assertEqual(len(res.files), 1)
        self.assertEqual(res.total_lines, 2)
        self.assertGreater(res.total_tokens, 0)


if __name__ == "__main__":
    unittest.main()
