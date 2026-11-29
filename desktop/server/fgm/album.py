"""Shared Google Photos album links.

The album itself is read through the volunteer's signed-in browser (see bridge.py):
shared albums are often shared with a Google account rather than by a public key,
and Google answers a signed-out request with "not found" — so this module never
talks to Google; it only understands the links.
"""
import re
from urllib.parse import parse_qs, urlparse

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{6,}$")


class AlbumError(Exception):
    pass


class AlbumLink:
    def __init__(self, album_id, key=None, kind="share"):
        self.album_id = album_id
        self.key = key
        self.kind = kind  # share | short | own-album


def parse_link(value):
    """Accept a /share/ link (with or without key), a photo link inside an album, or a bare album ID.

    Short links (photos.app.goo.gl) are returned with album_id None; the browser resolves them.
    """
    value = (value or "").strip().strip("<>\"'")
    if not value:
        raise AlbumError("Please give the album link (it starts with https://photos.google.com/share/).")
    if "://" not in value:
        if value.startswith(("photos.", "goo.gl")):
            value = "https://" + value
        elif ID_PATTERN.match(value):
            return AlbumLink(value)
        else:
            raise AlbumError("That doesn't look like a Google Photos album link.")
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host in ("photos.app.goo.gl", "goo.gl"):
        return AlbumLink(None, kind="short")
    if host != "photos.google.com":
        raise AlbumError("That isn't a Google Photos link. Album links start with https://photos.google.com/share/.")
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "u" and parts[1].isdigit():
        parts = parts[2:]  # /u/1/share/... when signed in to a second account
    key = (parse_qs(parsed.query).get("key") or [None])[0]
    if len(parts) >= 2 and parts[0] == "share" and ID_PATTERN.match(parts[1]):
        return AlbumLink(parts[1], key=key if key and ID_PATTERN.match(key) else None)
    if len(parts) >= 2 and parts[0] == "album" and ID_PATTERN.match(parts[1]):
        return AlbumLink(parts[1], kind="own-album")
    raise AlbumError("That Google Photos link isn't an album link. Open the album and copy the link from the "
                     "address bar.")
