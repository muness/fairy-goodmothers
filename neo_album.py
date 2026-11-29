#!/usr/bin/env python3
"""Download a shared Google Photos album as a ZIP through BrowserOS neo, then stage it privately.

Optional. Use it only when BrowserOS neo is installed and signed in to the Google
account the album was shared with. Some albums are shared with an account rather
than through a public key link. Those return 404 when fetched signed out, so the
signed-in browser has to do the download.

What it does, using only the browser's normal UI:
  1. Connects to the local BrowserOS neo MCP endpoint (loopback addresses only).
  2. Lists tabs first, names its session, and opens the album in a new background tab.
     It doesn't touch other tabs.
  3. Clicks the album's "More options" menu, then "Download all". Google Photos builds
     the ZIP, and the browser saves it to its usual downloads folder.
  4. Checks that the ZIP is new, complete, and has safe entry names. Then it copies it
     to private/intake/ (folder 0700, file 0600) and closes its own tab.

It never extracts the archive, changes album sharing, or uses stored credentials.
It doesn't print photo links, pair photos, or assign dress IDs.

  python3 neo_album.py --album 'https://photos.google.com/share/ALBUM_ID'
  python3 neo_album.py --album 'https://photos.google.com/share/ALBUM_ID' --zip ~/Downloads/Album.zip

The endpoint comes from --endpoint or NEO_MCP_URL (BrowserOS neo serves
http://127.0.0.1:9010/mcp by default). --zip skips the browser and only checks and
stages a ZIP that was already downloaded, for example by Claude Desktop through
its own BrowserOS neo connector.

Implements the MCP Streamable HTTP transport (spec 2025-06-18) with the standard
library, so this repository still has no dependencies.
"""
import argparse
import ipaddress
import json
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

PROTOCOL_VERSION = "2025-06-18"
DEFAULT_DIR = Path(__file__).resolve().parent / "private" / "intake"
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{6,}$")
MEDIA_SUFFIXES = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".mp4", ".mov", ".m4v"}
MAX_UNCOMPRESSED = 8 * 1024 ** 3  # refuse archives that would expand past 8 GiB
CLOCK_SKEW = 5  # seconds of tolerance when checking that the download is fresh
REQUEST_TIMEOUT = 90
DOWNLOAD_TIMEOUT = 600
SETUP_HINT = ("Open BrowserOS neo, sign in to the Google account the album was shared with, "
              "and check that the album opens there.")

# Runs inside BrowserOS neo's `run` sandbox (the `browser` SDK, not the page).
# It reads the page through the accessibility snapshot and clicks by ref, like a person would.
OPEN_MENU_JS = r"""
const page = await browser.open(%(url)s);
const refOf = (text, re) => {
  const line = text.split('\n').find(l => re.test(l));
  const m = line && line.match(/ref=(e\d+)/);
  return m ? m[1] : null;
};
let snap = await page.snapshot({ mode: 'interactive' });
const out = { pageId: page.id, url: snap.url, state: 'no-menu', ref: null,
              signIn: /\bSign in\b/i.test(snap.text) };
const more = refOf(snap.text, /More options/i);
if (!more) return out;
await page.click(more);
await page.waitForText('Download all', { timeout: 10000 });
snap = await page.snapshot({ mode: 'interactive' });
out.ref = refOf(snap.text, /Download all/i);
out.state = out.ref ? 'ready' : 'no-download-all';
return out;
"""


class IntakeError(Exception):
    pass


# --- album links -----------------------------------------------------------------

def album_id_from_url(url):
    """Return the album ID from a photos.google.com/share/<id> URL, else None."""
    parsed = urlparse(url or "")
    parts = parsed.path.strip("/").split("/")
    if parsed.scheme == "https" and parsed.hostname == "photos.google.com" \
            and len(parts) >= 2 and parts[0] == "share" and ID_PATTERN.match(parts[1]):
        return parts[1]
    return None


def check_album_url(url):
    """Accept a shared-album link (photos.google.com/share/... or a photos.app.goo.gl short link)."""
    url = (url or "").strip()
    if album_id_from_url(url):
        return url
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname == "photos.app.goo.gl" \
            and ID_PATTERN.match(parsed.path.strip("/")):
        return url
    raise IntakeError("That isn't a shared Google Photos album link. Paste a link that starts with "
                      "https://photos.google.com/share/ or https://photos.app.goo.gl/.")


def check_endpoint(endpoint):
    """Only talk to a BrowserOS neo on this computer: the album link must not leave the machine."""
    if not endpoint:
        raise IntakeError("BrowserOS neo isn't configured. Set NEO_MCP_URL (usually "
                          "http://127.0.0.1:9010/mcp) or pass --endpoint.")
    parsed = urlparse(endpoint)
    host = parsed.hostname or ""
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if parsed.scheme != "http" or not local:
        raise IntakeError(f"Refusing endpoint {endpoint!r}: only a local BrowserOS neo "
                          "(http://127.0.0.1:PORT/mcp) is supported.")
    return endpoint


# --- MCP Streamable HTTP client ----------------------------------------------------

class McpHttpClient:
    """Minimal MCP client for the Streamable HTTP transport: JSON-RPC over POST,
    replies as application/json or text/event-stream, session in Mcp-Session-Id."""

    def __init__(self, endpoint, client_name="claude", opener=None):
        self.endpoint = check_endpoint(endpoint)
        self.client_name = client_name
        self.session_id = None
        self.next_id = 1
        # No proxies: a loopback endpoint must never be routed elsewhere.
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _post(self, message, timeout):
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(self.endpoint, json.dumps(message).encode("utf-8"),
                                         headers, method="POST")
        try:
            with self.opener.open(request, timeout=timeout) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                return response.headers.get("Content-Type", ""), response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            raise IntakeError(f"BrowserOS neo answered HTTP {error.code}. Is the endpoint right?")
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise IntakeError(f"Can't reach BrowserOS neo at {self.endpoint} ({reason}). "
                              "Is BrowserOS neo running?")

    @staticmethod
    def _messages(content_type, body):
        if "text/event-stream" in content_type:
            for event in re.split(r"\r?\n\r?\n", body):
                data = "\n".join(line[5:].lstrip() for line in event.splitlines()
                                 if line.startswith("data:"))
                if data.strip():
                    yield json.loads(data)
        elif body.strip():
            parsed = json.loads(body)
            yield from (parsed if isinstance(parsed, list) else [parsed])

    def request(self, method, params=None, timeout=REQUEST_TIMEOUT):
        rid, self.next_id = self.next_id, self.next_id + 1
        message = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            message["params"] = params
        content_type, body = self._post(message, timeout)
        for reply in self._messages(content_type, body):
            if reply.get("id") == rid and "method" not in reply:
                if "error" in reply:
                    raise IntakeError(f"BrowserOS neo error: {reply['error'].get('message', reply['error'])}")
                return reply.get("result", {})
        raise IntakeError(f"BrowserOS neo sent no reply to {method}.")

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._post(message, REQUEST_TIMEOUT)

    def initialize(self):
        result = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                             "clientInfo": {"name": self.client_name, "version": "1"}})
        self.notify("notifications/initialized")
        return result

    def call_tool(self, name, arguments, timeout=REQUEST_TIMEOUT):
        result = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        text = "\n".join(b.get("text", "") for b in result.get("content", []) if b.get("type") == "text")
        if result.get("isError"):
            raise IntakeError(neo_error(text))
        return result, text

    def close(self):
        """End the session (spec: DELETE with the session header). Best effort."""
        if not self.session_id:
            return
        request = urllib.request.Request(self.endpoint, method="DELETE",
                                         headers={"Mcp-Session-Id": self.session_id,
                                                  "MCP-Protocol-Version": PROTOCOL_VERSION})
        try:
            self.opener.open(request, timeout=10).close()
        except (urllib.error.URLError, OSError):
            pass
        self.session_id = None


def neo_error(text):
    if "browser link lost" in text:
        return ("BrowserOS neo is running but has lost its browser window. Open BrowserOS neo, "
                "wait until it reconnects, and try again.")
    first = text.strip().splitlines()[0] if text.strip() else "unknown error"
    return f"BrowserOS neo refused the step: {first[:300]}"


def run_value(result, text):
    """Pull the script's return value out of a `run` tool result."""
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        for key in ("value", "result"):
            if key in structured:
                return structured[key]
    for candidate in (text, *text.splitlines()):
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed.get("value", parsed) if "value" in parsed else parsed
    raise IntakeError("BrowserOS neo returned an unexpected run result.")


def download_info(result, text):
    structured = result.get("structuredContent")
    info = structured if isinstance(structured, dict) else {}
    if not info.get("path"):
        try:
            parsed = json.loads(text)
            info = parsed if isinstance(parsed, dict) else {}
        except ValueError:  # download names often contain spaces: take the whole line up to .zip
            match = re.search(r"(/[^\n\"']*?\.zip)(?=[\"'\s,)]|$)", text, re.M)
            info = {"path": match.group(1)} if match else {}
    if not info.get("path"):
        raise IntakeError("BrowserOS neo didn't report where it saved the download.")
    return info


# --- browser flow ----------------------------------------------------------------

def download_with_neo(client, album_url):
    """Drive the album page in BrowserOS neo. Returns (local zip path, landed album ID, started)."""
    started = time.time()
    client.initialize()
    # Etiquette: list before opening anything on a new connection.
    client.call_tool("tabs", {"action": "list"})
    client.call_tool("name_session", {"name": "album intake", "category": "data-extraction",
                                      "summary": "Download a shared photo album as a zip for local intake"})
    result, text = client.call_tool("run", {"code": OPEN_MENU_JS % {"url": json.dumps(album_url)},
                                            "timeout": 60000})
    found = run_value(result, text)
    page_id, landed = found.get("pageId"), found.get("url") or ""
    host = urlparse(landed).hostname or ""
    if host.endswith("accounts.google.com") or (found.get("state") == "no-menu" and found.get("signIn")):
        raise IntakeError("Google asked BrowserOS neo to sign in. " + SETUP_HINT +
                          f" The album tab is left open (page {page_id}) so you can sign in there.")
    album_id = album_id_from_url(landed)
    if not album_id:
        raise IntakeError("The link didn't open a shared album in BrowserOS neo. " + SETUP_HINT)
    if found.get("state") != "ready":
        raise IntakeError("The album opened, but its More options > Download all item wasn't found. "
                          "Either the album isn't shared with the account signed in to BrowserOS neo, "
                          "or Google Photos changed its menu. " + SETUP_HINT +
                          f" The tab is left open (page {page_id}).")
    result, text = client.call_tool("download", {"page": page_id, "ref": found["ref"]},
                                    timeout=DOWNLOAD_TIMEOUT)
    info = download_info(result, text)
    return Path(info["path"]), album_id, started, page_id


# --- staging ---------------------------------------------------------------------

def inspect_zip(path):
    """Check the archive without extracting it. Returns entry counts."""
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            total = 0
            for info in infos:
                name = info.filename
                if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) \
                        or ".." in re.split(r"[\\/]", name):
                    raise IntakeError(f"The ZIP has an unsafe entry name: {name!r}.")
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise IntakeError(f"The ZIP contains a symlink: {name!r}.")
                total += info.file_size
            if total > MAX_UNCOMPRESSED:
                raise IntakeError("The ZIP would expand to more than 8 GiB. Refusing it.")
            bad = archive.testzip()
            if bad:
                raise IntakeError(f"The ZIP is damaged (entry {bad!r}). Download it again.")
    except zipfile.BadZipFile:
        raise IntakeError("The download isn't a complete ZIP. It may have been cut off. Try again.")
    files = [i for i in infos if not i.is_dir()]
    media = [i for i in files if Path(i.filename).suffix.lower() in MEDIA_SUFFIXES]
    if not media:
        raise IntakeError("The ZIP has no photos or videos in it.")
    return {"entries": len(files), "media": len(media),
            "jpg": sum(Path(i.filename).suffix.lower() in (".jpg", ".jpeg") for i in media),
            "uncompressed_bytes": total}


def stage_zip(source, album_id, dest_dir=DEFAULT_DIR, fresh_since=None):
    source = Path(source).expanduser()
    if not source.is_absolute():
        source = source.resolve()
    try:
        info = os.lstat(source)
    except FileNotFoundError:
        raise IntakeError(f"No file at {source}.")
    if not stat.S_ISREG(info.st_mode):
        raise IntakeError(f"{source} isn't a regular file.")
    if fresh_since is not None and info.st_mtime < fresh_since - CLOCK_SKEW:
        raise IntakeError("BrowserOS neo pointed at an older file, not a fresh download. Try again.")
    counts = inspect_zip(source)

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = dest_dir / f"album-{album_id or 'unknown'}-{stamp}.zip"
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out, open(source, "rb") as src:
            while chunk := src.read(1024 * 1024):
                out.write(chunk)
        if tmp.stat().st_size != info.st_size:
            raise IntakeError("Copying the ZIP came up short. Try again.")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {"album": album_id, "file": str(target), "bytes": info.st_size, **counts}


def intake(album_url, endpoint=None, zip_path=None, dest_dir=DEFAULT_DIR, client=None):
    album_url = check_album_url(album_url)
    if zip_path:
        return {**stage_zip(zip_path, album_id_from_url(album_url), dest_dir), "source": "zip"}
    client = client or McpHttpClient(endpoint)
    try:
        path, album_id, started, page_id = download_with_neo(client, album_url)
        summary = {**stage_zip(path, album_id, dest_dir, fresh_since=started), "source": "browseros-neo",
                   "browser_download": str(path), "closed_tab": None}
        try:  # done with the tab this run opened; other tabs are left alone
            client.call_tool("tabs", {"action": "close", "page": page_id})
            summary["closed_tab"] = page_id
        except IntakeError:
            pass
        return summary
    finally:
        client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="neo_album.py",
        description="Download a shared Google Photos album as a ZIP through a signed-in BrowserOS neo, "
                    "then stage it in private/intake/. Prints a summary without photo links.")
    parser.add_argument("--album", required=True, metavar="LINK", help="Shared album link")
    parser.add_argument("--endpoint", default=os.environ.get("NEO_MCP_URL"),
                        help="Local BrowserOS neo MCP endpoint (default: $NEO_MCP_URL)")
    parser.add_argument("--zip", type=Path, metavar="PATH",
                        help="Skip the browser: check and stage a ZIP you already downloaded")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR, help="Where to stage (default: private/intake)")
    options = parser.parse_args(argv)
    try:
        summary = intake(options.album, options.endpoint, options.zip, options.out_dir)
    except IntakeError as error:
        print(f"neo_album: {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
