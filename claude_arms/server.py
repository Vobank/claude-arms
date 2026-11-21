"""A minimal MCP server over stdio (JSON-RPC 2.0, newline-delimited), standard library only.

Implements: ``initialize``, ``notifications/initialized``, ``ping``, ``tools/list``,
``tools/call``. Tool failures are returned as results with ``isError: true`` (so
the model sees them); protocol problems are JSON-RPC errors.
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from typing import Any, BinaryIO, Dict, List, Optional

from . import __version__
from .config import Config
from .tools import INSTRUCTIONS, TOOL_NAMES, Session, ToolError, text_block, tool_list

log = logging.getLogger("claude_arms")

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 8 * 1024 * 1024

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


def _error(id_: Any, code: int, message: str) -> Dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _result(id_: Any, result: Dict) -> Dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


class MCPServer:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.initialized = False
        self.tools = tool_list(session.cfg)

    def handle(self, msg: Any) -> Optional[Dict]:
        """Handle one decoded JSON-RPC message; return the response or None for notifications."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "invalid request")
        method = msg.get("method")
        id_ = msg.get("id")
        is_notification = "id" not in msg
        if not isinstance(method, str):
            if is_notification or "result" in msg or "error" in msg:
                return None  # a response to something we never sent; ignore
            return _error(id_, INVALID_REQUEST, "missing method")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return None if is_notification else _error(id_, INVALID_PARAMS, "params must be an object")
        if is_notification:
            if method == "notifications/initialized":
                self.initialized = True
            return None
        try:
            if method == "initialize":
                return _result(id_, self._initialize(params))
            if method == "ping":
                return _result(id_, {})
            if method == "tools/list":
                return _result(id_, {"tools": self.tools})
            if method == "tools/call":
                return self._call(id_, params)
            return _error(id_, METHOD_NOT_FOUND, "method not found: %s" % method)
        except Exception:
            log.error("internal error handling %s:\n%s", method, traceback.format_exc())
            return _error(id_, INTERNAL_ERROR, "internal error")

    def _initialize(self, params: Dict) -> Dict:
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "claude-arms", "title": "claude-arms (hands and eyes)", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    def _call(self, id_: Any, params: Dict) -> Dict:
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str):
            return _error(id_, INVALID_PARAMS, "tools/call needs a tool name")
        if not isinstance(args, dict):
            return _error(id_, INVALID_PARAMS, "arguments must be an object")
        if name not in TOOL_NAMES:
            return _error(id_, INVALID_PARAMS, "unknown tool: %s" % name)
        try:
            content: List[Dict] = self.session.call(name, args)
            return _result(id_, {"content": content, "isError": False})
        except ToolError as e:
            return _result(id_, {"content": [text_block(str(e))], "isError": True})
        except Exception as e:
            log.error("tool %s crashed:\n%s", name, traceback.format_exc())
            return _result(id_, {"content": [text_block("claude-arms internal error in %s: %s: %s"
                                                        % (name, type(e).__name__, e))], "isError": True})

    def handle_line(self, line: bytes) -> Optional[bytes]:
        line = line.strip()
        if not line:
            return None
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._encode(_error(None, PARSE_ERROR, "parse error"))
        if isinstance(msg, list):  # JSON-RPC batch (older protocol revisions)
            if not msg:
                return self._encode(_error(None, INVALID_REQUEST, "empty batch"))
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return self._encode(out) if out else None
        resp = self.handle(msg)
        return self._encode(resp) if resp is not None else None

    @staticmethod
    def _encode(obj: Any) -> bytes:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"

    def serve(self, rfile: BinaryIO, wfile: BinaryIO) -> None:
        while True:
            line = rfile.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE and not line.endswith(b"\n"):
                # drain the rest of an oversized line, then report
                while line and not line.endswith(b"\n"):
                    line = rfile.readline(MAX_LINE)
                out = self._encode(_error(None, INVALID_REQUEST, "message too large"))
            else:
                try:
                    out = self.handle_line(line)
                except Exception:  # never let one bad message take the server down
                    log.error("unhandled error:\n%s", traceback.format_exc())
                    out = self._encode(_error(None, INTERNAL_ERROR, "internal error"))
            if out:
                wfile.write(out)
                wfile.flush()


def startup_line(session: Session) -> str:
    if session.host_enabled:
        host = "ENABLED at startup - the user is asked to confirm in a dialog on first use"
    else:
        host = "disabled"
    return "claude-arms %s ready (target=%s, host control %s)" % (__version__, session.target, host)


def main(argv: Optional[List[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="claude-arms %(levelname)s: %(message)s")
    if sys.version_info < (3, 9):
        sys.stderr.write("claude-arms needs Python 3.9 or newer\n")
        return 1
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # stray prints must never corrupt the protocol stream
    cfg = Config.from_env()
    session = Session(cfg)
    log.info("%s", startup_line(session))
    try:
        MCPServer(session).serve(rfile, wfile)
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        session.close()
    return 0
