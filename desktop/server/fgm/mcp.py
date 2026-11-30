"""A small Model Context Protocol server over stdio, using only the standard library.

Implements the parts of MCP that Claude Desktop uses for a local tool server:
initialize, ping, tools/list, tools/call, prompts/list, prompts/get, and
progress notifications. Messages are newline-delimited JSON-RPC 2.0 on
stdin/stdout. Anything else printed by this process goes to stderr, so a
stray print() cannot corrupt the protocol stream.
"""
import json
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


class ToolError(Exception):
    """An error the person or Claude can act on. Returned as an isError tool result."""


class Tool:
    def __init__(self, name, title, description, input_schema, handler, annotations=None):
        self.name = name
        self.title = title
        self.description = description
        self.input_schema = input_schema
        self.handler = handler
        self.annotations = annotations or {}

    def listing(self):
        entry = {"name": self.name, "title": self.title, "description": self.description,
                 "inputSchema": self.input_schema}
        if self.annotations:
            entry["annotations"] = dict(self.annotations, title=self.title)
        return entry


class Prompt:
    def __init__(self, name, title, description, arguments, render):
        self.name = name
        self.title = title
        self.description = description
        self.arguments = arguments
        self.render = render

    def listing(self):
        return {"name": self.name, "title": self.title, "description": self.description,
                "arguments": self.arguments}


class Context:
    """Passed to tool handlers so long-running tools can report progress."""

    def __init__(self, server, progress_token):
        self._server = server
        self._token = progress_token
        self._count = 0

    def progress(self, message, progress=None, total=None):
        if self._token is None:
            return
        self._count += 1
        params = {"progressToken": self._token, "progress": progress if progress is not None else self._count,
                  "message": message}
        if total is not None:
            params["total"] = total
        self._server.send({"jsonrpc": "2.0", "method": "notifications/progress", "params": params})


def text_result(text, structured=None, images=(), is_error=False):
    content = [{"type": "text", "text": text}]
    for data, mime in images:
        content.append({"type": "image", "data": data, "mimeType": mime})
    result = {"content": content, "isError": is_error}
    if structured is not None:
        # Some clients (Claude Code among them) show the model only structuredContent when it's present,
        # so the plain-language text, with its next steps, rides along in it too.
        result["structuredContent"] = {**structured, "message": text} if isinstance(structured, dict) and \
            "message" not in structured else structured
    return result


class Server:
    def __init__(self, name, version, title, instructions, tools, prompts=()):
        self.name = name
        self.version = version
        self.title = title
        self.instructions = instructions
        self.tools = {t.name: t for t in tools}
        self.prompts = {p.name: p for p in prompts}
        self._lock = threading.Lock()
        self._out = None
        self._pool = ThreadPoolExecutor(max_workers=4)

    # -- transport -----------------------------------------------------------
    def send(self, message):
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._out.write(line + "\n")
            self._out.flush()

    def serve(self, stdin=None, stdout=None):
        if stdout is None:
            # Keep a private handle on the real stdout for protocol messages, then point
            # file descriptor 1 and sys.stdout at stderr so nothing else can write there.
            stdout = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
            os.dup2(2, 1)
            sys.stdout = sys.stderr
        self._out = stdout
        stdin = stdin or sys.stdin.buffer
        for raw in stdin:
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            raw = raw.strip()
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            if isinstance(message, list):  # batches (2025-03-26) — answer each
                for item in message:
                    self._dispatch(item)
            else:
                self._dispatch(message)
        self._pool.shutdown(wait=True)

    # -- dispatch ------------------------------------------------------------
    def _dispatch(self, message):
        if not isinstance(message, dict) or "method" not in message:
            return  # responses to requests we never send, or junk
        method, msg_id = message["method"], message.get("id")
        params = message.get("params") or {}
        if msg_id is None:
            return  # notifications: initialized, cancelled, roots/list_changed …
        if method == "tools/call":
            self._pool.submit(self._answer, msg_id, method, params)
        else:
            self._answer(msg_id, method, params)

    def _answer(self, msg_id, method, params):
        try:
            result = self._handle(method, params)
            self.send({"jsonrpc": "2.0", "id": msg_id, "result": result})
        except _RpcError as error:
            self.send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": error.code, "message": str(error)}})
        except Exception as error:  # noqa: BLE001 — never let one request kill the server
            traceback.print_exc(file=sys.stderr)
            self.send({"jsonrpc": "2.0", "id": msg_id,
                       "error": {"code": -32603, "message": f"Internal error: {error}"}})

    def _handle(self, method, params):
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            return {"protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
                    "serverInfo": {"name": self.name, "title": self.title, "version": self.version},
                    "instructions": self.instructions}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [t.listing() for t in self.tools.values()]}
        if method == "prompts/list":
            return {"prompts": [p.listing() for p in self.prompts.values()]}
        if method == "prompts/get":
            prompt = self.prompts.get(params.get("name"))
            if prompt is None:
                raise _RpcError(-32602, f"Unknown prompt: {params.get('name')}")
            return {"description": prompt.description,
                    "messages": [{"role": "user", "content": {"type": "text",
                                                              "text": prompt.render(params.get("arguments") or {})}}]}
        if method == "tools/call":
            return self._call_tool(params)
        if method in ("resources/list", "resources/templates/list"):
            return {"resources": []} if method == "resources/list" else {"resourceTemplates": []}
        raise _RpcError(-32601, f"Method not found: {method}")

    def _call_tool(self, params):
        tool = self.tools.get(params.get("name"))
        if tool is None:
            raise _RpcError(-32602, f"Unknown tool: {params.get('name')}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise _RpcError(-32602, "Tool arguments must be an object.")
        token = (params.get("_meta") or {}).get("progressToken")
        try:
            return tool.handler(arguments, Context(self, token))
        except ToolError as error:
            return text_result(str(error), is_error=True)


class _RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
