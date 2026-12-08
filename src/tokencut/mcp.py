"""Zero-dependency Model Context Protocol (MCP) stdio server for tokencut."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .core import scan_paths, scan_text
from .report import render_json

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "tokencut_scan",
        "description": (
            "Profile codebase token weight, heaviest files, LLM context-window fit, "
            "input cost estimates, and optional .llmignore suggestions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Directories or files to scan (defaults to ['.']).",
                },
                "top": {"type": "integer", "default": 15, "description": "Number of heaviest files to return."},
                "budget": {"type": "integer", "description": "Optional token budget cap to check against."},
                "extensions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional file extensions filter (e.g. ['.py', '.ts']).",
                },
                "ignore": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Additional gitignore-style patterns to exclude.",
                },
                "suggest_ignore": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include .llmignore recommendations for heavy non-code files.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "tokencut_text",
        "description": "Estimate token count and LLM input costs for a raw text snippet or prompt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text or prompt content to measure."},
                "label": {"type": "string", "default": "<text>", "description": "Optional label for the content."},
                "budget": {"type": "integer", "description": "Optional token budget cap to check against."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]


def _rpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_scan(arguments: dict[str, Any]) -> tuple[str, bool]:
    paths = [str(p) for p in (arguments.get("paths") or ["."])]
    top = max(1, int(arguments.get("top", 15)))
    budget = int(arguments["budget"]) if arguments.get("budget") is not None else None
    result = scan_paths(
        paths,
        extensions=arguments.get("extensions") or None,
        ignore_patterns=[str(p) for p in (arguments.get("ignore") or [])],
        use_gitignore=True,
    )
    out = render_json(result, top_n=top, budget=budget, show_suggest_ignore=bool(arguments.get("suggest_ignore", True)))
    return out.strip(), False


def _tool_text(arguments: dict[str, Any]) -> tuple[str, bool]:
    if "text" not in arguments:
        return json.dumps({"error": "Missing required argument 'text'."}), True
    budget = int(arguments["budget"]) if arguments.get("budget") is not None else None
    result = scan_text(str(arguments["text"]), label=str(arguments.get("label", "<text>")))
    return render_json(result, top_n=1, budget=budget, show_suggest_ignore=False).strip(), False


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if not isinstance(method, str):
        return _rpc_err(req_id, -32600, "Invalid Request: missing method")
    if req_id is None and method.startswith("notifications/"):
        return None
    if method == "initialize":
        return _rpc_ok(
            req_id,
            {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tokencut", "version": __version__},
            },
        )
    if method == "ping":
        return _rpc_ok(req_id, {})
    if method == "tools/list":
        return _rpc_ok(req_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _rpc_err(req_id, -32602, "Invalid params: arguments must be an object")
        handler = {"tokencut_scan": _tool_scan, "tokencut_text": _tool_text}.get(name)
        if handler is None:
            return _rpc_err(req_id, -32602, f"Unknown tool: {name}")
        try:
            text, is_error = handler(arguments)
        except Exception as exc:
            text, is_error = json.dumps({"error": str(exc)}), True
        return _rpc_ok(req_id, {"content": [{"type": "text", "text": text}], "isError": is_error})

    return None if req_id is None else _rpc_err(req_id, -32601, f"Method not found: {method}")


def serve_stdio(in_stream: TextIO | None = None, out_stream: TextIO | None = None) -> int:
    inp = in_stream or sys.stdin
    out = out_stream or sys.stdout

    for raw_line in inp:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = _rpc_err(None, -32700, f"Parse error: {exc.msg}")
        else:
            resp = handle_request(req) if isinstance(req, dict) else _rpc_err(None, -32600, "Invalid Request")

        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
    return 0
