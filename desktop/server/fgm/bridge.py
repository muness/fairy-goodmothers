"""Read a shared album through the volunteer's signed-in browser via the Browser Recipes bridge.

Uses the same recipe as ./album-links (google-photos/list-shared-album-photos).
The recipe returns each photo's link and its Google Photos label (which holds
the taken time). It does not return image bytes.
"""
import base64
import binascii
import json
import os
import re
import subprocess
from pathlib import Path
import sys
from datetime import datetime
from urllib.parse import urlparse

ADAPTER_ID = "google-photos"
RECIPE_ID = "list-shared-album-photos"
FETCH_RECIPE_ID = "fetch-shared-album-photo"
DOCS_ADAPTER_ID = "google-docs"
DOWNLOAD_RECIPE_ID = "download-original-file"
TIMEOUT = 120
BUNDLED_CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "browser_recipes",
                           "browser-recipes")

SETUP_STEPS = ("Ask Claude to check setup: it walks you through installing Browser Recipes from the Chrome Web "
               "Store and connecting it, one step at a time.")


class BridgeError(Exception):
    pass


def find_cli(configured=None):
    """Command (argv list) for the Browser Recipes command-line client.

    Normally the copy bundled with this extension (vendor/browser_recipes), run with this Python. It talks to
    whichever Browser Recipes connection is running in Chrome. BROWSER_RECIPES_BIN overrides it.
    """
    if configured and not configured.startswith("${"):
        path = os.path.expanduser(configured)
        if os.path.isfile(path) and os.name == "nt" and not path.lower().endswith((".exe", ".bat", ".cmd")):
            return [sys.executable, path]  # Windows can't start a script by its #! line
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return [path]
        raise BridgeError(f"The Browser Recipes program set in the extension settings wasn't found: {configured}")
    if os.path.isfile(BUNDLED_CLI):
        return [sys.executable, BUNDLED_CLI]
    return None


def bridge_state_dir():
    """Windows: where the Browser Recipes host and client keep the key they find each other by. The connection's
    launcher sets LOCALAPPDATA to this folder for the host, and call() does for the client, because a packaged Claude
    sees a private copy of the real LOCALAPPDATA and the two would never meet."""
    return Path(os.path.expanduser("~")) / ".fairy-goodmothers" / "bridge"


def call(cli, command, args):
    cli = [cli] if isinstance(cli, str) else list(cli)
    env = None
    if os.name == "nt":
        state = bridge_state_dir()
        state.mkdir(parents=True, exist_ok=True)  # Browser Recipes makes only its own folder inside it
        env = {**os.environ, "LOCALAPPDATA": str(state)}
    try:
        # stdin=DEVNULL: the client must never read the MCP messages meant for this server.
        done = subprocess.run(cli + [command, json.dumps(args)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT, stdin=subprocess.DEVNULL, env=env)
    except FileNotFoundError:
        raise BridgeError(f"Browser Recipes program not found: {cli[-1]}")
    except subprocess.TimeoutExpired:
        raise BridgeError("The browser didn't answer in time. Check that Chrome is open.")
    for stream in (done.stdout, done.stderr):
        try:
            parsed = json.loads(stream)
        except ValueError:
            continue
        if isinstance(parsed, dict) and "error" in parsed:
            error = parsed["error"] or {}
            raise BridgeError(f"Browser Recipes: {error.get('code', 'ERROR')}: {error.get('message', '')}".strip())
        if done.returncode == 0 and stream is done.stdout:
            return parsed
    detail = (done.stderr or done.stdout or "").strip().splitlines()
    raise BridgeError(f"Browser Recipes gave an unexpected reply (exit {done.returncode})"
                      + (f": {detail[-1][:200]}" if detail else "."))


def disconnected(error):
    """True when the CLI couldn't reach a running connection (Chrome closed, or the bridge switched off)."""
    text = str(error)
    return "Bridge disconnected" in text or "BRIDGE_ERROR" in text


def album_of(link):
    parts = [p for p in urlparse(link).path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "u":
        parts = parts[2:]
    return parts[1] if len(parts) >= 4 and parts[0] == "share" and parts[2] == "photo" else None


def photo_of(link):
    parts = [p for p in urlparse(link).path.split("/") if p]
    return parts[-1] if "photo" in parts else None


def read_tab(cli, tab_id):
    result = call(cli, "run", {"tabId": tab_id, "adapterId": ADAPTER_ID, "recipeId": RECIPE_ID, "inputs": {}})
    rows = (result.get("outputs") or {}).get("photos") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise BridgeError("The Google Photos recipe replied without a photo list.")
    photos, seen = [], set()
    for row in rows:
        attributes = (row.get("attributes") if isinstance(row, dict) else None) or {}
        link = attributes.get("href")
        if not link or link in seen:
            continue
        seen.add(link)
        photos.append({"photo_link": link, "photo_id": photo_of(link), "label": attributes.get("aria-label", "")})
    return photos


def _has_google_photos(catalog):
    return ADAPTER_ID in json.dumps(catalog)


def has_recipe(catalog, recipe_id):
    for adapter in catalog if isinstance(catalog, list) else []:
        if isinstance(adapter, dict) and adapter.get("id", adapter.get("adapterId")) == ADAPTER_ID:
            return recipe_id in json.dumps(adapter.get("recipes", []))
    return False


OPEN_SETTINGS = ("In Chrome, click the Browser Recipes icon (in the puzzle-piece menu if it's hidden) and open its "
                 "Settings.")
# Browser Recipes 0.3.0 downloads pictures in its background, so the Google Photos grant also covers Google's two
# image servers; earlier versions list only photos.google.com. Grant each one that's listed.
SITES = {ADAPTER_ID: ("Google Photos", ["https://photos.google.com", "https://photos.fife.usercontent.google.com",
                                        "https://lh3.googleusercontent.com"]),
         DOCS_ADAPTER_ID: ("Google Docs, Sheets and Slides", ["https://docs.google.com",
                                                              "https://drive.usercontent.google.com"])}


def recipe_status(cli, adapter_id, recipe_ids, catalog=None):
    """'ready', 'not_granted' (installed, but its sites aren't allowed), 'not_installed', or 'unknown'.

    The bridge has no single status call: `definitions.list` lists every installed recipe, and `catalog` lists only
    the ones whose sites are allowed. The difference tells which setup step is missing.
    """
    catalog = call(cli, "catalog", {}) if catalog is None else catalog
    granted = next((a for a in catalog if isinstance(a, dict) and a.get("id") == adapter_id), None) \
        if isinstance(catalog, list) else None
    if granted and all(r in json.dumps(granted.get("recipes", [])) for r in recipe_ids):
        return "ready"
    try:
        definitions = call(cli, "definitions.list", {})
    except BridgeError:
        return "unknown"
    installed = {(r.get("adapterId"), r.get("id")) for r in (definitions or {}).get("recipes", [])
                 if isinstance(r, dict)}
    return "not_granted" if all((adapter_id, r) in installed for r in recipe_ids) else "not_installed"


def recipe_steps(adapter_id, status):
    """Plain steps for the Browser Recipes Settings page, using its own labels."""
    name, sites = SITES[adapter_id]
    grant = ("under \"Site access\", click \"Grant access\" next to " + sites[0]
             + (" and next to each of " + " and ".join(sites[1:]) + " that's listed" if len(sites) > 2 else
                " and next to " + sites[1] if len(sites) == 2 else "")
             + ", clicking Allow each time Chrome asks.")
    if status == "not_installed":
        return [OPEN_SETTINGS + f" Under \"Community catalog\", find {name} (marked Included) and click Install.",
                "Then, " + grant]
    return [OPEN_SETTINGS + " Then " + grant]


FETCH_ERRORS = {
    "TARGET_UNAVAILABLE": "That photo isn't loaded in the browser's album grid right now (Google Photos unloads tiles "
                          "that are scrolled far away). Scroll the album to that photo, then try again.",
    "AMBIGUOUS_TARGET": "The album grid shows that photo twice. Reload the album page and try again.",
    "PATH_NOT_ALLOWED": "The browser tab isn't showing this album any more. Open the album link again in grid view.",
    "ORIGIN_CHANGED": "The browser tab left the album while the photo was loading. Open the album again and retry.",
    "IMAGE_UNAVAILABLE": "Google Photos hasn't drawn that photo's picture in the album tab (or asked to sign in). "
                         "Chrome pauses a page whose window is minimized or covered, so keep the album window in "
                         "view, scroll to the photo, and try again.",
    "OUTPUT_TOO_LARGE": "That picture is larger than the browser connection allows.",
    "MEDIA_NOT_ALLOWED": "The picture comes from an address Browser Recipes doesn't allow for Google Photos.",
    "OPERATION_DISABLED": "Browser Recipes isn't allowed to read pictures on photos.google.com. In Browser Recipes "
                          "settings, turn on \"Read documents and attachments\" for photos.google.com.",
}


def fetch_reason(text):
    """The short phrase Browser Recipes (0.3.0 and later) adds to a failed photo, saying which check failed."""
    found = re.search(r"\(([a-z0-9 ,'-]{1,120})\)\s*$", text, re.IGNORECASE)
    return found.group(1) if found else None


def fetch_photo(cli, tab_id, photo_url):
    """Ask the signed-in browser for ONE photo (recipe fetch-shared-album-photo). Returns (bytes, mime).

    The browser downloads the picture with its own session (Google's image links need its cookies) at most
    2048 px per side, and hands back the bytes; nothing else is downloaded.
    """
    try:
        result = call(cli, "run", {"tabId": tab_id, "adapterId": ADAPTER_ID, "recipeId": FETCH_RECIPE_ID,
                                   "inputs": {"photo-url": photo_url}})
    except BridgeError as error:
        text = str(error)
        for code, explanation in FETCH_ERRORS.items():
            if code in text:
                reason = fetch_reason(text)
                raise BridgeError(f"{explanation} ({code}" + (f": {reason})" if reason else ")"))
        try:
            catalog = call(cli, "catalog", {})
        except BridgeError:
            catalog = None
        if catalog is not None and not has_recipe(catalog, FETCH_RECIPE_ID):
            raise BridgeError("Browser Recipes doesn't have the 'fetch-shared-album-photo' recipe yet. In Browser "
                              "Recipes → Installed library, install the updated Google Photos catalog, then try again.")
        raise
    image = (result.get("outputs") or {}).get("image") if isinstance(result, dict) else None
    if not isinstance(image, dict) or not isinstance(image.get("base64"), str):
        raise BridgeError("The browser didn't return a picture for this photo. Make sure the album is open in grid "
                          "view and the photo has loaded, then try again.")
    try:
        data = base64.b64decode(image["base64"], validate=True)
    except (ValueError, binascii.Error):
        raise BridgeError("The browser returned a damaged picture. Try the photo again.")
    if not data:
        raise BridgeError("The browser returned an empty picture. Try the photo again.")
    return data, image.get("mimeType") or "image/jpeg"


def read_album(cli, album_id, tab_id=None):
    """Return (tab_id, photos) for the album. Raises BridgeError naming the exact cause."""
    if tab_id is not None:
        photos = read_tab(cli, tab_id)
        if album_id and photos and not all(album_of(p["photo_link"]) == album_id for p in photos):
            raise BridgeError(f"Browser tab {tab_id} is showing a different album.")
        if not photos:
            raise BridgeError(f"Browser tab {tab_id} shows no album photos. Open the album in grid view.")
        return tab_id, photos
    tabs = call(cli, "tabs", {})
    tabs = tabs if isinstance(tabs, list) else []
    candidates = [t.get("tabId") for t in tabs if ADAPTER_ID in (t.get("adapterIds") or [])]
    if not candidates:
        catalog = call(cli, "catalog", {})
        if not _has_google_photos(catalog):
            raise BridgeError("Browser Recipes is running, but the Google Photos adapter isn't installed and "
                              "granted, so it can't see any Google Photos tab (its catalog has no google-photos "
                              "adapter).\n" + SETUP_STEPS)
        raise BridgeError("Browser Recipes has the Google Photos adapter, but no Google Photos tab is open in that "
                          "browser. Open the shared album there in grid view, scroll to the bottom, and try again.")
    found = []
    for candidate in candidates:
        try:
            photos = read_tab(cli, candidate)
        except BridgeError:
            continue
        if photos and (not album_id or all(album_of(p["photo_link"]) == album_id for p in photos)):
            found.append((candidate, photos))
    if not found:
        raise BridgeError(f"{len(candidates)} Google Photos tab(s) are open, but none shows this album in grid view. "
                          "Open the album link in the browser and try again.")
    if len(found) > 1 and not album_id:
        raise BridgeError("More than one Google Photos album is open (tabs " + ", ".join(str(t) for t, _ in found)
                          + "). Give the album link so I can pick the right one.")
    # The same album open in several tabs: use the one that has loaded the most photos.
    return max(found, key=lambda tab_photos: len(tab_photos[1]))


_LABEL_TIME = re.compile(
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(\d{4}),?\s+"
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?[\s  ]*([AaPp])\.?[Mm]")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def label_time(label):
    """Parse 'Photo - Portrait - Nov 28, 2026, 2:16:25 PM' → naive local datetime (or None)."""
    match = _LABEL_TIME.search(label or "")
    if not match:
        return None
    month, day, year, hour, minute, second, half = match.groups()
    hour = int(hour) % 12 + (12 if half.lower() == "p" else 0)
    try:
        return datetime(int(year), _MONTHS.index(month) + 1, int(day), hour, int(minute), int(second or 0))
    except ValueError:
        return None


DOWNLOAD_ERRORS = {
    "PERMISSION_REQUIRED": "Browser Recipes doesn't have site access for Google Docs, Sheets and Slides yet. "
                           + OPEN_SETTINGS + " Then under \"Site access\", click \"Grant access\" next to "
                           "https://docs.google.com and next to https://drive.usercontent.google.com, and click "
                           "Allow when Chrome asks.",
    "OPERATION_DISABLED": "Browser Recipes isn't allowed to read documents on Google Docs or Drive's download "
                          "address. In Browser Recipes settings, turn on \"Read documents and attachments\" for "
                          "docs.google.com and drive.usercontent.google.com.",
    "FILE_UNAVAILABLE": "Google Drive didn't hand over the file. Either it's a Google Sheet rather than an Excel file "
                        "(then use the Google Sheets connector), or the signed-in Google account can't download it.",
    "PATH_NOT_ALLOWED": "The Google tab isn't showing a file. Open the inventory spreadsheet itself, then try again.",
    "ORIGIN_CHANGED": "The tab moved to another page while the file was downloading. Open the spreadsheet again and "
                      "retry.",
    "OUTPUT_TOO_LARGE": "The file is larger than Browser Recipes can hand over (8 MB). Download it from Drive by "
                        "hand instead.",
}


def _has_download_recipe(catalog):
    for adapter in catalog if isinstance(catalog, list) else []:
        if isinstance(adapter, dict) and adapter.get("id", adapter.get("adapterId")) == DOCS_ADAPTER_ID:
            return DOWNLOAD_RECIPE_ID in json.dumps(adapter.get("recipes", []))
    return False


def download_open_file(cli, tab_id=None):
    """Download the original file open in a Google Docs, Sheets or Slides tab. Returns (tab_id, name, bytes, mime).

    The browser fetches the file with its own Google session; nothing is converted. The CLI's tab list has no
    addresses, so without a tab ID exactly one Google Docs/Sheets/Slides tab must be open.
    """
    if tab_id is None:
        tabs = call(cli, "tabs", {})
        candidates = [t.get("tabId") for t in (tabs if isinstance(tabs, list) else [])
                      if DOCS_ADAPTER_ID in (t.get("adapterIds") or [])]
        if not candidates:
            status = recipe_status(cli, DOCS_ADAPTER_ID, [DOWNLOAD_RECIPE_ID])
            status = "not_installed" if status == "unknown" else status  # an older Browser Recipes
            if status in ("not_installed", "not_granted"):
                lead = ("Browser Recipes doesn't have the Google Docs, Sheets and Slides recipes yet."
                        if status == "not_installed" else
                        "The Google Docs, Sheets and Slides recipes are installed, but Browser Recipes isn't allowed "
                        "on their sites yet.")
                raise BridgeError(" ".join([lead] + recipe_steps(DOCS_ADAPTER_ID, status)))
            raise BridgeError("No Google Sheets tab is open in the browser Browser Recipes uses. Open the inventory "
                              "spreadsheet from Google Drive there, then try again.")
        if len(candidates) > 1:
            raise BridgeError(f"{len(candidates)} Google Docs, Sheets or Slides tabs are open, and I can't tell which "
                              "one is the inventory. Close the others, keeping only the inventory spreadsheet, then "
                              "try again.")
        tab_id = candidates[0]
    try:
        result = call(cli, "run", {"tabId": tab_id, "adapterId": DOCS_ADAPTER_ID, "recipeId": DOWNLOAD_RECIPE_ID,
                                   "inputs": {}})
    except BridgeError as error:
        text = str(error)
        for code, explanation in DOWNLOAD_ERRORS.items():
            if code in text:
                raise BridgeError(f"{explanation} ({code})")
        if "RECIPE_NOT_FOUND" in text or "ADAPTER_NOT_FOUND" in text or "UNKNOWN_RECIPE" in text:
            raise BridgeError("Browser Recipes doesn't have the 'Download the original file' recipe yet. In Browser "
                              "Recipes → Settings → Community catalog, install or update Google Docs, Sheets and "
                              "Slides, then try again.")
        raise
    file = (result.get("outputs") or {}).get("file") if isinstance(result, dict) else None
    if not isinstance(file, dict) or not isinstance(file.get("base64"), str):
        raise BridgeError("The browser didn't return a file. Make sure the spreadsheet is open, then try again.")
    try:
        data = base64.b64decode(file["base64"], validate=True)
    except (ValueError, binascii.Error):
        raise BridgeError("The browser returned a damaged file. Try again.")
    if not data:
        raise BridgeError("The browser returned an empty file. Try again.")
    return tab_id, str(file.get("name") or "inventory.xlsx"), data, file.get("mimeType") or "application/octet-stream"
