"""Zero-dependency Model Context Protocol (MCP) stdio server for tokencut."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .render import render_json
from .scanner import scan_paths, scan_text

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
                "top": {
                    "type": "integer",
                    "default": 15,
                    "description": "Number of heaviest files to return.",
                },
                "budget": {
                    "type": "integer",
                    "description": "Optional token budget cap to check against.",
                },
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
                "text": {
                    "type": "string",
                    "description": "Text or prompt content to measure.",
                },
                "label": {
                    "type": "string",
                    "default": "<text>",
                    "description": "Optional label for the measured content.",
                },
                "budget": {
                    "type": "integer",
                    "description": "Optional token budget cap to check against.",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]


def _tool_scan(arguments: dict[str, Any]) -> tuple[str, bool]:
    paths = [str(p) for p in (arguments.get("paths") or ["."])]
    top = max(1, int(arguments.get("top", 15)))
    budget = arguments.get("budget")
    if budget is not None:
        budget = int(budget)
    extensions = arguments.get("extensions") or None
    ignore_patterns = [str(p) for p in (arguments.get("ignore") or [])]
    suggest_ignore = bool(arguments.get("suggest_ignore", True))

    result = scan_paths(
        paths,
        extensions=extensions,
        ignore_patterns=ignore_patterns,
        use_gitignore=True,
    )
    return (
        render_json(
            result,
            top_n=top,
            budget=budget,
            show_suggest_ignore=suggest_ignore,
        ).strip(),
        False,
    )


def _tool_text(arguments: dict[str, Any]) -> tuple[str, bool]:
    if "text" not in arguments:
        return json.dumps({"error": "Missing required argument 'text'."}), True
    text = str(arguments["text"])
    label = str(arguments.get("label", "<text>"))
    budget = arguments.get("budget")
    if budget is not None:
        budget = int(budget)
    result = scan_text(text, label=label)
    return (
        render_json(
            result,
            top_n=1,
            budget=budget,
            show_suggest_ignore=False,
        ).strip(),
        False,
    )


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if not isinstance(method, str):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method"},
        }

    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_version = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tokencut", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
            }
        try:
            if name == "tokencut_scan":
                text, is_error = _tool_scan(arguments)
            elif name == "tokencut_text":
                text, is_error = _tool_text(arguments)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                }
        except Exception as exc:
            text, is_error = json.dumps({"error": str(exc)}), True

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": is_error,
            },
        }

    if req_id is None:
        return None

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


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
            resp: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc.msg}"},
            }
        else:
            if not isinstance(req, dict):
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            else:
                resp = handle_request(req)

        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()

    return 0
