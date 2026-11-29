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
import shutil
import subprocess
from datetime import datetime
from urllib.parse import urlparse

ADAPTER_ID = "google-photos"
RECIPE_ID = "list-shared-album-photos"
FETCH_RECIPE_ID = "fetch-shared-album-photo"
TIMEOUT = 120
COMMON_LOCATIONS = ("~/.local/bin/browser-recipes", "/opt/homebrew/bin/browser-recipes",
                    "/usr/local/bin/browser-recipes")

SETUP_STEPS = (
    "1. In the browser, open Browser Recipes → Installed library and install the catalog that contains the "
    "Google Photos adapter (google-photos).\n"
    "2. Approve the browser's permission prompt for https://photos.google.com.\n"
    "3. In Browser Recipes settings, keep \"Allow programs on this computer to run recipes\" turned on.\n"
    "4. Open the shared album in that browser, in grid view, and scroll to the bottom so every photo loads.")


class BridgeError(Exception):
    pass


def find_cli(configured=None):
    if configured and not configured.startswith("${"):
        path = os.path.expanduser(configured)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
        raise BridgeError(f"The Browser Recipes program set in the extension settings wasn't found: {configured}")
    found = shutil.which("browser-recipes")
    if found:
        return found
    for candidate in COMMON_LOCATIONS:
        path = os.path.expanduser(candidate)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def call(cli, command, args):
    try:
        done = subprocess.run([cli, command, json.dumps(args)], capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise BridgeError(f"Browser Recipes program not found: {cli}")
    except subprocess.TimeoutExpired:
        raise BridgeError("The browser didn't answer in time. Check that the browser is open.")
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


FETCH_ERRORS = {
    "TARGET_UNAVAILABLE": "That photo isn't loaded in the browser's album grid right now (Google Photos unloads tiles "
                          "that are scrolled far away). Scroll the album to that photo, then try again.",
    "AMBIGUOUS_TARGET": "The album grid shows that photo twice. Reload the album page and try again.",
    "PATH_NOT_ALLOWED": "The browser tab isn't showing this album any more. Open the album link again in grid view.",
    "ORIGIN_CHANGED": "The browser tab left the album while the photo was loading. Open the album again and retry.",
    "IMAGE_UNAVAILABLE": "Google Photos hasn't shown that photo's picture yet (or asked to sign in). Scroll to it, "
                         "wait for it to appear, and try again.",
    "OUTPUT_TOO_LARGE": "That picture is larger than the browser connection allows.",
    "MEDIA_NOT_ALLOWED": "The picture comes from an address Browser Recipes doesn't allow for Google Photos.",
    "OPERATION_DISABLED": "Browser Recipes isn't allowed to read pictures on photos.google.com. In Browser Recipes "
                          "settings, turn on \"Read documents and attachments\" for photos.google.com.",
}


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
                raise BridgeError(f"{explanation} ({code})")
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


def status(cli):
    """Short readiness summary for check_setup."""
    if not cli:
        return {"ready": False, "detail": "Browser Recipes program not found on this computer (optional)."}
    try:
        catalog = call(cli, "catalog", {})
    except BridgeError as error:
        return {"ready": False, "detail": str(error)}
    if not _has_google_photos(catalog):
        return {"ready": False, "detail": "Google Photos adapter not installed and granted.\n" + SETUP_STEPS}
    try:
        tabs = call(cli, "tabs", {})
    except BridgeError as error:
        return {"ready": False, "detail": str(error)}
    count = sum(1 for t in tabs or [] if ADAPTER_ID in (t.get("adapterIds") or []))
    if not has_recipe(catalog, FETCH_RECIPE_ID):
        return {"ready": False, "detail": "Google Photos adapter granted, but the 'fetch-shared-album-photo' recipe "
                "isn't installed, so photos can be listed but not viewed. Install the updated Google Photos catalog "
                f"in Browser Recipes → Installed library. ({count} Google Photos tab(s) open.)"}
    return {"ready": True, "detail": f"Google Photos adapter and recipes ready; {count} Google Photos tab(s) open."}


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
