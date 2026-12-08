from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tokencut.cli import main, parse_budget
from tokencut.mcp import handle_request, serve_stdio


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
