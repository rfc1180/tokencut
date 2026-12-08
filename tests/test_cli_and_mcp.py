from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tokencut.cli import main, parse_budget
from tokencut.core import scan_text
from tokencut.mcp import handle_request, serve_stdio
from tokencut.report import render_report


class TestCLI(unittest.TestCase):
    def test_parse_budget(self) -> None:
        self.assertEqual(parse_budget("1000"), 1000)
        self.assertEqual(parse_budget("128k"), 128_000)
        self.assertEqual(parse_budget("1.5M"), 1_500_000)
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_budget("0")
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_budget("abc")

    def test_budget_pass_and_fail_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("def hello():\n    return 'world'\n" * 20, encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_pass = main([str(root), "--budget", "100k", "--no-color"])
            self.assertEqual(rc_pass, 0)
            self.assertIn("PASS", buf.getvalue())

            buf_fail = io.StringIO()
            with redirect_stdout(buf_fail):
                rc_fail = main([str(root), "--budget", "5", "--no-color"])
            self.assertEqual(rc_fail, 1)
            self.assertIn("FAIL", buf_fail.getvalue())

    def test_json_output_and_suggest_ignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "package-lock.json").write_text('{"name": "demo"}\n' * 50, encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([str(root), "--json", "--budget", "50k", "--suggest-ignore", "--top", "5"])
            self.assertEqual(rc, 0)

            data = json.loads(buf.getvalue())
            self.assertEqual(data["summary"]["files"], 2)
            self.assertFalse(data["budget"]["exceeded"])
            self.assertEqual(data["suggest_ignore"][0]["pattern"], "package-lock.json")
            self.assertGreaterEqual(len(data["models"]), 5)

    def test_missing_path_returns_exit_code_2(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            rc = main(["/nonexistent_tokencut_path_xyz"])
        self.assertEqual(rc, 2)
        self.assertIn("Path not found", err.getvalue())

    def test_stdin_dash_mode(self) -> None:
        fake_stdin = io.StringIO("line one\nline two\nline three\n")
        out = io.StringIO()
        with patch("sys.stdin", fake_stdin), redirect_stdout(out):
            rc = main(["-", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["root"], "<stdin>")
        self.assertEqual(data["summary"]["lines"], 3)
        self.assertGreater(data["summary"]["tokens"], 0)

    def test_diff_mode_cli_and_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for args in (
                ["init"],
                ["config", "user.name", "Test User"],
                ["config", "user.email", "test@example.com"],
            ):
                subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

            (root / "unchanged.py").write_text("A = 1\n", encoding="utf-8")
            (root / "changed.py").write_text("B = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "base"], check=True, capture_output=True)

            (root / "changed.py").write_text("B = 2\n" * 20, encoding="utf-8")
            (root / "added.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "pr"], check=True, capture_output=True)

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([str(root), "--diff", "HEAD~1", "--json", "--budget", "50k"])
            self.assertEqual(rc, 0)
            data = json.loads(out.getvalue())
            self.assertIn("(diff HEAD~1)", data["root"])
            self.assertEqual({f["path"] for f in data["top_files"]}, {"changed.py", "added.py"})
            self.assertFalse(data["budget"]["exceeded"])

            out_fail = io.StringIO()
            with redirect_stdout(out_fail):
                rc_fail = main([str(root), "--diff", "HEAD~1", "--budget", "1", "--no-color"])
            self.assertEqual(rc_fail, 1)
            self.assertIn("FAIL", out_fail.getvalue())

            err = io.StringIO()
            with redirect_stderr(err):
                rc_bad = main([str(root), "--diff", "no-such-ref-xyz"])
            self.assertEqual(rc_bad, 2)
            self.assertIn("tokencut:", err.getvalue())

    def test_no_color_env_spec_compliance(self) -> None:
        res = scan_text("def demo():\n    return 1\n", label="demo.py")
        with patch("sys.stdout.isatty", return_value=True):
            with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
                self.assertNotIn("\033[", render_report(res, no_color=False))

            with patch.dict(os.environ, {"NO_COLOR": ""}, clear=False):
                self.assertIn("\033[", render_report(res, no_color=False))

            env_without = {k: v for k, v in os.environ.items() if k != "NO_COLOR"}
            with patch.dict(os.environ, env_without, clear=True):
                self.assertIn("\033[", render_report(res, no_color=False))
                self.assertNotIn("\033[", render_report(res, no_color=True))


class TestMCP(unittest.TestCase):
    def test_initialize_and_tools_list(self) -> None:
        init = handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        self.assertEqual(init["result"]["serverInfo"]["name"], "tokencut")

        tools = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual({t["name"] for t in tools["result"]["tools"]}, {"tokencut_scan", "tokencut_text"})

    def test_tokencut_text_and_scan_stdio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
            requests = [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "tokencut_text", "arguments": {"text": "Hello world from tokencut MCP server!"}},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "tokencut_scan", "arguments": {"paths": [tmp], "top": 5}},
                    }
                ),
            ]
            out = io.StringIO()
            self.assertEqual(serve_stdio(io.StringIO("\n".join(requests) + "\n"), out), 0)
            resps = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(resps), 2)
            self.assertFalse(resps[0]["result"]["isError"])
            self.assertFalse(resps[1]["result"]["isError"])
            scan_data = json.loads(resps[1]["result"]["content"][0]["text"])
            self.assertGreater(scan_data["summary"]["tokens"], 0)


if __name__ == "__main__":
    unittest.main()
