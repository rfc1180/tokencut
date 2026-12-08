import io
import json
import tempfile
import unittest
from pathlib import Path

from tokencut.mcp_server import handle_request, serve_stdio


class TokenCutMcpServerTests(unittest.TestCase):
    def test_initialize_and_tools_list(self):
        init = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            }
        )
        self.assertEqual(init["result"]["serverInfo"]["name"], "tokencut")

        tools = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in tools["result"]["tools"]}
        self.assertEqual(names, {"tokencut_scan", "tokencut_text"})

    def test_tokencut_text_and_scan_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
            requests = [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "tokencut_text",
                            "arguments": {"text": "Hello world from tokencut MCP server!"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "tokencut_scan",
                            "arguments": {"paths": [tmp], "top": 5},
                        },
                    }
                ),
            ]
            out = io.StringIO()
            code = serve_stdio(io.StringIO("\n".join(requests) + "\n"), out)
            self.assertEqual(code, 0)
            resps = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(resps), 2)
            self.assertFalse(resps[0]["result"]["isError"])
            self.assertFalse(resps[1]["result"]["isError"])
            scan_data = json.loads(resps[1]["result"]["content"][0]["text"])
            self.assertGreater(scan_data["summary"]["tokens"], 0)


if __name__ == "__main__":
    unittest.main()
