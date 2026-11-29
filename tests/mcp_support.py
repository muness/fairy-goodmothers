"""Test helpers for the Desktop MCP server: a real stdio MCP client and synthetic photos.

Everything here is synthetic. No real album, photo, or retailer data.
"""
import base64
import json
import os
import queue
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "desktop" / "server" / "fgm_server.py"
FAKE_BRIDGE = ROOT / "tests" / "fake-browser-recipes"
FIXTURES = ROOT / "tests" / "fixtures"
PENDING_IDENTITY = FIXTURES / "store-identity-pending.json"

# A 16x12 solid-colour JPEG generated for these tests.
TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1x"
    "eXBkeFxlZ2P/2wBDARESEhgVGC8aGi9jQjhCY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAAR"
    "CAAMABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEG"
    "E1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWG"
    "h4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEB"
    "AQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYk"
    "NOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0"
    "tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwC5RRRXQegf/9k=")


def exif_segment(taken=None, offset=None, orientation=None, big_endian=False):
    """Build an APP1 EXIF segment with DateTimeOriginal / OffsetTimeOriginal / Orientation."""
    e = ">" if big_endian else "<"
    ifd0 = []
    if orientation is not None:
        ifd0.append((0x0112, 3, 1, struct.pack(e + "HH", orientation, 0)))
    exif_entries = []
    if taken:
        exif_entries.append((0x9003, 2, taken.encode() + b"\x00"))
    if offset:
        exif_entries.append((0x9011, 2, offset.encode() + b"\x00"))
    n0 = len(ifd0) + (1 if exif_entries else 0)
    ifd0_at = 8
    exif_at = ifd0_at + 2 + 12 * n0 + 4
    data_at = exif_at + 2 + 12 * len(exif_entries) + 4
    blob = b""
    out = (b"MM" if big_endian else b"II") + struct.pack(e + "HI", 42, ifd0_at)
    out += struct.pack(e + "H", n0)
    for tag, kind, count, value in ifd0:
        out += struct.pack(e + "HHI", tag, kind, count) + value
    if exif_entries:
        out += struct.pack(e + "HHII", 0x8769, 4, 1, exif_at)
    out += struct.pack(e + "I", 0)
    out += struct.pack(e + "H", len(exif_entries))
    for tag, kind, raw in exif_entries:
        out += struct.pack(e + "HHII", tag, kind, len(raw), data_at + len(blob))
        blob += raw
    out += struct.pack(e + "I", 0) + blob
    payload = b"Exif\x00\x00" + out
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def jpeg_with_exif(**kwargs):
    return TINY_JPEG[:2] + exif_segment(**kwargs) + TINY_JPEG[2:]


# --------------------------------------------------------------------------- stdio MCP client

class McpStdioClient:
    """Speaks MCP to the server over its stdin/stdout, exactly as Claude Desktop does."""

    def __init__(self, env=None, extra_pythonpath=(), command=None):
        full_env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("FGM_", "NEO_", "BROWSER_RECIPES", "XDG_RUNTIME_DIR"))}
        # Never let a test reach a real Browser Recipes connection: the bundled client finds the bridge socket
        # under XDG_RUNTIME_DIR, so point it at an empty private folder unless the test supplies one.
        self._runtime = tempfile.mkdtemp(prefix="fgm-runtime-")
        full_env["XDG_RUNTIME_DIR"] = self._runtime
        full_env["FGM_STORE_IDENTITY"] = str(PENDING_IDENTITY)
        full_env.update(env or {})
        if extra_pythonpath:
            full_env["PYTHONPATH"] = os.pathsep.join(str(p) for p in extra_pythonpath)
        self.proc = subprocess.Popen(command or [sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=full_env, text=True, encoding="utf-8")
        self.lines = queue.Queue()
        self.raw_stdout = []
        self.notifications = []
        threading.Thread(target=self._pump, daemon=True).start()
        self.stderr = []
        threading.Thread(target=lambda: [self.stderr.append(l) for l in self.proc.stderr], daemon=True).start()
        self._next = 0

    def _pump(self):
        for line in self.proc.stdout:
            self.raw_stdout.append(line)
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None, timeout=60):
        self._next += 1
        msg_id = self._next
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        while True:
            line = self.lines.get(timeout=timeout)
            if line is None:
                raise RuntimeError("server exited: " + "".join(self.stderr[-20:]))
            message = json.loads(line)  # every stdout line must be JSON-RPC
            if message.get("id") == msg_id:
                return message
            if "method" in message:
                self.notifications.append(message)

    def initialize(self):
        reply = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "fgm-tests", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply["result"]

    def call(self, name, arguments=None, progress_token=None, timeout=60):
        params = {"name": name, "arguments": arguments or {}}
        if progress_token is not None:
            params["_meta"] = {"progressToken": progress_token}
        reply = self.request("tools/call", params, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass


def text_of(result):
    return "\n".join(c["text"] for c in result["content"] if c["type"] == "text")


def images_of(result):
    return [c for c in result["content"] if c["type"] == "image"]
