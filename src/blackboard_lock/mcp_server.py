"""Zero-dependency stdio MCP server (JSON-RPC 2.0) with strict realpath workspace sandboxing."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .engine import build_blind_pack, freeze_specs, get_repo_status, verify_repo

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "bb_status",
        "description": "Inspect blackboard-lock status, locked modules, and current verification verdict.",
        "inputSchema": {
            "type": "object",
            "properties": {"repo_dir": {"type": "string", "description": "Repository path (default current directory)."}},
        },
    },
    {
        "name": "bb_freeze",
        "description": "Freeze BLACKBOARD.md, module plain-language specs (R1..Rn), and governance SHA-256 into .lock.json.",
        "inputSchema": {
            "type": "object",
            "properties": {"repo_dir": {"type": "string", "description": "Repository path."}},
            "required": ["repo_dir"],
        },
    },
    {
        "name": "bb_blind_pack",
        "description": "Generate a spec-hidden blind reverse-translation bundle for a single module.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_dir": {"type": "string", "description": "Repository path."},
                "module": {"type": "string", "description": "Module ID (e.g., M01)."},
            },
            "required": ["repo_dir", "module"],
        },
    },
    {
        "name": "bb_verify",
        "description": "Run fail-closed blackboard verification (anti-self-grading, single-module isolation, receipt & audit match).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_dir": {"type": "string", "description": "Repository path."},
                "git_hook": {"type": "boolean", "default": False},
                "ci": {"type": "boolean", "default": False},
                "base": {"type": "string", "description": "Optional base commit SHA for CI history audit."},
            },
            "required": ["repo_dir"],
        },
    },
]


def _safe_repo_path(raw: str) -> Path:
    """Resolve repo path strictly within allowed workspace root (rejects '..' traversal escapes)."""
    raw_str = str(raw or ".").strip()
    if ".." in Path(raw_str).parts:
        raise ValueError("Path traversal ('..') is forbidden in MCP tool arguments.")
    resolved = Path(raw_str).expanduser().resolve()
    allowed_root = os.environ.get("BB_LOCK_WORKSPACE_ROOT", "").strip()
    if allowed_root:
        root_path = Path(allowed_root).expanduser().resolve()
        if not resolved.is_relative_to(root_path):
            raise ValueError(f"Repository path escapes BB_LOCK_WORKSPACE_ROOT ({root_path}).")
    if not resolved.is_dir():
        raise ValueError(f"Repository directory does not exist: {resolved}")
    return resolved


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    repo = _safe_repo_path(str(args.get("repo_dir", ".")))
    if name == "bb_status":
        return get_repo_status(repo)
    if name == "bb_freeze":
        return freeze_specs(repo)
    if name == "bb_blind_pack":
        return {"module": str(args.get("module", "")), "bundle": build_blind_pack(repo, str(args.get("module", "")))}
    if name == "bb_verify":
        ok, msg = verify_repo(repo, git_hook=bool(args.get("git_hook")), ci=bool(args.get("ci")), base=args.get("base"))
        return {"passed": ok, "exit_code": 0 if ok else 10, "message": msg}
    raise ValueError(f"Unknown MCP tool: {name}")


def handle_rpc_request(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 request and return response dict (or None for notifications)."""
    req_id = msg.get("id")
    if req_id is None:
        return None
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        info = {"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": {"name": "blackboard-lock", "version": __version__}}
        return {"jsonrpc": "2.0", "id": req_id, "result": info}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}
    if method == "tools/call":
        try:
            payload = _call_tool(str(params.get("name", "")), dict(params.get("arguments") or {}))
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}]}}
        except Exception as exc:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": f"Error: {exc}"}]}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _read_message(stream: Any) -> tuple[dict[str, Any] | None, str]:
    line = stream.readline()
    if not line:
        return None, "eof"
    if line.lower().startswith(b"content-length:"):
        length = int(line.split(b":", 1)[1].strip())
        while True:
            hdr = stream.readline()
            if hdr in (b"\r\n", b"\n", b""):
                break
        return json.loads(stream.read(length).decode("utf-8")), "framed"
    stripped = line.strip()
    return ({}, "skip") if not stripped else (json.loads(stripped.decode("utf-8")), "jsonl")


def _write_message(stream: Any, payload: dict[str, Any], mode: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if mode == "framed":
        stream.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def run_stdio_server() -> int:
    """Run stdio MCP server loop supporting both JSONL and Content-Length framing."""
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    while True:
        msg, mode = _read_message(inp)
        if mode == "eof":
            return 0
        if mode == "skip" or msg is None:
            continue
        resp = handle_rpc_request(msg)
        if resp is not None:
            _write_message(out, resp, mode)


if __name__ == "__main__":
    raise SystemExit(run_stdio_server())
