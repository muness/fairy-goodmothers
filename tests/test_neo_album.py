"""Tests for neo_album.py against a synthetic local MCP server.

The server speaks the MCP Streamable HTTP transport (SSE replies, Mcp-Session-Id), so
the real client code runs end to end. All albums, pages, and ZIPs are synthetic. Nothing
here contacts a browser or Google Photos. The live run is documented in README.md.
"""
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import neo_album  # noqa: E402

ALBUM_ID = "SYNTHETIC-ALBUM-A"
ALBUM_URL = f"https://photos.google.com/share/{ALBUM_ID}"


def make_zip(path, names=("PXL_20260102_150700000.jpg", "PXL_20260102_150800000.MP.jpg"), raw=None):
    if raw is not None:
        path.write_bytes(raw)
        return path
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"synthetic-jpeg-bytes " + name.encode())
    return path


class FakeNeo:
    """Records tool calls; per-test handlers decide replies."""

    def __init__(self):
        self.calls, self.deleted, self.headers = [], [], []
        self.run_value = {"pageId": 7, "url": ALBUM_URL, "state": "ready", "ref": "e42", "signIn": False}
        self.download = None
        self.errors = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_DELETE(self):
                fake.deleted.append(self.headers.get("Mcp-Session-Id"))
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.headers.append(dict(self.headers))
                if "id" not in body:
                    self.send_response(202)
                    self.end_headers()
                    return
                result = fake.handle(body)
                payload = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
                data = f"event: message\nid: 1\ndata: \n\nevent: message\ndata: {payload}\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Mcp-Session-Id", "synthetic-session")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def handle(self, body):
        if body["method"] == "initialize":
            return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.calls.append((name, args))
        if name in self.errors:
            return {"content": [{"type": "text", "text": self.errors[name]}], "isError": True}
        if name == "run":
            return {"content": [{"type": "text", "text": json.dumps(self.run_value)}],
                    "structuredContent": {"value": self.run_value}}
        if name == "download":
            return {"content": [{"type": "text", "text": f"saved {self.download['path']}"}],
                    "structuredContent": self.download}
        return {"content": [{"type": "text", "text": "ok"}]}

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class NeoAlbumTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.downloads = self.tmp / "Downloads"
        self.downloads.mkdir()
        self.out = self.tmp / "private" / "intake"
        self.neo = FakeNeo()
        self.addCleanup(self.neo.stop)

    def fresh_download(self, **kwargs):
        path = make_zip(self.downloads / "Album.zip", **kwargs)
        self.neo.download = {"path": str(path), "name": path.name, "size": path.stat().st_size}
        return path

    def intake(self, url=ALBUM_URL):
        return neo_album.intake(url, endpoint=self.neo.url, dest_dir=self.out)

    def test_downloads_through_own_tab_and_stages_private_copy(self):
        source = self.fresh_download()
        summary = self.intake()
        names = [name for name, _ in self.neo.calls]
        self.assertEqual(names, ["tabs", "name_session", "run", "download", "tabs"])
        self.assertEqual(self.neo.calls[0][1], {"action": "list"})
        self.assertIn(json.dumps(ALBUM_URL), self.neo.calls[2][1]["code"])
        self.assertIn("browser.open(", self.neo.calls[2][1]["code"])
        self.assertEqual(self.neo.calls[3][1], {"page": 7, "ref": "e42"})
        self.assertEqual(self.neo.calls[4][1], {"action": "close", "page": 7})
        staged = Path(summary["file"])
        self.assertEqual(staged.parent, self.out)
        self.assertEqual(staged.read_bytes(), source.read_bytes())
        self.assertTrue(source.exists(), "the browser's own download is left in place")
        self.assertEqual(stat.S_IMODE(staged.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual((summary["album"], summary["entries"], summary["jpg"], summary["source"]),
                         (ALBUM_ID, 2, 2, "browseros-neo"))
        self.assertEqual(summary["closed_tab"], 7)
        self.assertEqual(self.neo.deleted, ["synthetic-session"])
        self.assertTrue(all(h.get("Mcp-Session-Id") == "synthetic-session" for h in self.neo.headers[1:]))

    def test_signed_out_page_is_left_open_with_clear_message(self):
        self.neo.run_value = {"pageId": 9, "url": "https://accounts.google.com/v3/signin", "state": "no-menu",
                              "ref": None, "signIn": True}
        with self.assertRaisesRegex(neo_album.IntakeError, "sign in"):
            self.intake()
        self.assertNotIn("download", [n for n, _ in self.neo.calls])
        self.assertNotIn(("tabs", {"action": "close", "page": 9}), self.neo.calls)

    def test_album_not_shared_with_account_is_an_error_not_an_empty_result(self):
        self.neo.run_value = {"pageId": 9, "url": ALBUM_URL, "state": "no-menu", "ref": None, "signIn": False}
        with self.assertRaisesRegex(neo_album.IntakeError, "isn't shared with the account"):
            self.intake()
        self.assertFalse(self.out.exists())

    def test_lost_browser_link_names_the_fix(self):
        self.neo.errors["tabs"] = "browser link lost 30s ago and the server is reconnecting"
        with self.assertRaisesRegex(neo_album.IntakeError, "lost its browser window"):
            self.intake()

    def test_stale_download_is_rejected(self):
        source = self.fresh_download()
        old = time.time() - 3600
        os.utime(source, (old, old))
        with self.assertRaisesRegex(neo_album.IntakeError, "older file"):
            self.intake()
        self.assertFalse(self.out.exists())

    def test_truncated_zip_is_rejected(self):
        whole = io.BytesIO()
        with zipfile.ZipFile(whole, "w") as archive:
            archive.writestr("PXL_20260102_150700000.jpg", b"x" * 5000)
        self.fresh_download(raw=whole.getvalue()[:-40])
        with self.assertRaisesRegex(neo_album.IntakeError, "complete ZIP"):
            self.intake()

    def test_unsafe_entry_names_are_rejected(self):
        self.fresh_download(names=("../escape.jpg",))
        with self.assertRaisesRegex(neo_album.IntakeError, "unsafe entry"):
            self.intake()

    def test_download_path_with_spaces_from_text_reply(self):
        self.assertEqual(neo_album.download_info({}, "Downloaded to /home/u/Downloads/My album -1-001.zip (46 MB)")["path"],
                         "/home/u/Downloads/My album -1-001.zip")
        self.assertEqual(neo_album.download_info({"structuredContent": {"path": "/d/A b.zip"}}, "")["path"], "/d/A b.zip")
        with self.assertRaises(neo_album.IntakeError):
            neo_album.download_info({}, "Download failed")

    def test_zip_mode_stages_without_the_browser(self):
        source = make_zip(self.downloads / "Album.zip")
        summary = neo_album.intake(ALBUM_URL, zip_path=source, dest_dir=self.out)
        self.assertEqual(self.neo.calls, [])
        self.assertEqual((summary["source"], summary["album"], summary["entries"]), ("zip", ALBUM_ID, 2))

    def test_refuses_remote_endpoints_and_non_album_links(self):
        for endpoint in ("http://example.com/mcp", "https://127.0.0.1:9010/mcp", "http://10.0.0.5:9010/mcp", None):
            with self.assertRaises(neo_album.IntakeError):
                neo_album.check_endpoint(endpoint)
        neo_album.check_endpoint("http://127.0.0.1:9010/mcp")
        neo_album.check_endpoint("http://localhost:9010/mcp")
        for url in ("https://photos.google.com/album/X1234567", "http://photos.google.com/share/X1234567",
                    "https://evil.example/share/X1234567", "javascript:alert(1)"):
            with self.assertRaises(neo_album.IntakeError):
                neo_album.check_album_url(url)
        self.assertEqual(neo_album.check_album_url("https://photos.app.goo.gl/AbC123xyz"),
                         "https://photos.app.goo.gl/AbC123xyz")
        self.assertEqual(self.neo.calls, [])

    def test_cli_prints_summary_without_links(self):
        self.fresh_download()
        done = subprocess.run([sys.executable, str(ROOT / "neo_album.py"), "--album", ALBUM_URL,
                               "--out-dir", str(self.out)], capture_output=True, text=True,
                              env={**os.environ, "NEO_MCP_URL": self.neo.url})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("photos.google.com", done.stdout)
        self.assertEqual(json.loads(done.stdout)["entries"], 2)

    def test_cli_without_endpoint_explains_setup(self):
        env = {k: v for k, v in os.environ.items() if k != "NEO_MCP_URL"}
        done = subprocess.run([sys.executable, str(ROOT / "neo_album.py"), "--album", ALBUM_URL],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("NEO_MCP_URL", done.stderr)


if __name__ == "__main__":
    unittest.main()
