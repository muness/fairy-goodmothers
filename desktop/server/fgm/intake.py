"""Incremental donation intake: list an album, look at pending photos one at a time, save, build the CSV.

State lives in a SQLite database owned by `incremental_state.py` (repo root, or bundled next to the server):
which photos the album has shown, which still need a decision, what was observed, and which download
failed. Every run picks up where the last one stopped. A photo is marked done only when its observation
is saved, and a failed download leaves it pending for the next run.

Private files, all under the inventory folder (0700 folders, 0600 files):

    intake.sqlite3                  incremental state (photos, decisions, items, history)
    albums.json                     batch name and last browser tab per album
    cache/<album>/<photo>.jpg       the one copy downloaded for each photo looked at
    inventory/<batch>-inventory.xlsx  the file to open: an Inventory tab (one short row per dress) and a
                                      Metadata tab (every column below, same rows, all values as text)
    inventory/<batch>-observed.csv  items only
    inventory/<batch>-observed.xlsx items only, as a workbook (when built without retailer details)
    inventory/<batch>-inventory.csv final file: items plus retailer details, with photo links
    inventory/<batch>-enrichment.json   last retailer lookup, reused while items are unchanged
"""
import contextlib
import copy
import csv
import hashlib
import importlib
import io
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from . import album, bridge, imaging, onboarding, workbook

ITEM_FIELDS = ("inventory_number", "style", "tagged_color", "us_size", "retail_id", "code128_value", "tag_qr_url")
BASE_COLUMNS = ("inventory_number", "donation_batch", "style", "tagged_color", "us_size", "retail_id",
                "code128_value", "tag_photo_url", "tag_photo_taken", "overall_photo_url", "tag_qr_url", "review_note")
DETAIL_COLUMNS = ("item_key", "photo_links", "tag_photo_positions", "overall_photo_positions",
                  "other_photo_positions", "photo_association", "uncertain_fields", "field_sources",
                  "observation_note")
ROLES = ("tag", "overall", "detail", "other")
ASSOCIATIONS = ("confirmed", "uncertain")
# What a photo shows decides its route. Only a photo with both the Fairy Goodmothers number tag and the maker's
# tag goes into the inventory; every other kind is listed for the volunteer as not processable.
PHOTO_TYPES = ("both_tags", "inventory_tag_only", "maker_tag_only", "dress_only", "other")
PHOTO_TYPE_TEXT = {"both_tags": "both tags", "inventory_tag_only": "Fairy Goodmothers tag only",
                   "maker_tag_only": "maker's tag only", "dress_only": "dress, no tags", "other": "no dress tags"}
DECISIONS = ("item", "not_processable", "needs_review")
STORED_DECISION = {"not_processable": "no_inventory"}  # the progress database's name for it
ONLY_BOTH_TAGS = ("Only a photo that shows both the Fairy Goodmothers number tag and the maker's tag goes into the "
                  "inventory. Save this one with its photo_type and decision 'not_processable', or 'needs_review' "
                  "if a person must decide.")
LISTING_CAP = 500  # the list recipe returns at most this many photos per read
VIEW_EDGE = 1568    # longest edge sent to Claude
KEY_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")


class IntakeError(Exception):
    pass


class EnrichmentUnavailable(Exception):
    pass


# --------------------------------------------------------------------------- storage

FOLDER_NAME = "Fairy Goodmothers"


def default_folder():
    return Path.home() / "Documents" / FOLDER_NAME


def earlier_folder(chosen):
    """The progress folder an earlier install used, when the chosen one is a fresh default that holds none.

    The Cowork plugin up to 0.3.8 kept progress in ~/Documents/Fairy Goodmothers. The Desktop extension's default
    is Claude's own Documents folder, which on Windows can be elsewhere (OneDrive). Only a folder with the default
    name counts, so a folder the volunteer picked on purpose is never second-guessed.
    """
    earlier = default_folder()
    if chosen.name != FOLDER_NAME or (chosen / "intake.sqlite3").exists():
        return None
    try:
        same = chosen.resolve() == earlier.resolve()
    except OSError:
        same = False
    return earlier if not same and (earlier / "intake.sqlite3").is_file() else None


def data_dir():
    configured = os.environ.get("FGM_DATA_DIR", "").strip()
    if configured and not configured.startswith("${"):
        chosen = Path(configured).expanduser()
        return earlier_folder(chosen) or chosen
    repo = Path(__file__).resolve().parents[3]
    if (repo / "album-links").is_file():
        return repo / "private"
    return default_folder()


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path, data):
    private_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


_state = None
_state_path = None
_lock = threading.RLock()


def state():
    """Open (once) the incremental state database in the inventory folder."""
    global _state, _state_path
    path = private_dir(data_dir()) / "intake.sqlite3"
    with _lock:
        if _state is None or _state_path != path:
            try:
                module = importlib.import_module("incremental_state")
            except ImportError as error:
                raise IntakeError(f"The progress tracker (incremental_state.py) couldn't be loaded: {error}")
            _state = module.State(str(path))
            _state_path = path
            if os.path.exists(path):
                os.chmod(path, 0o600)
        return _state


def _lease_lost():
    module = sys.modules.get("incremental_state")
    return getattr(module, "LeaseLost", ()) if module else ()


def _albums_file():
    return data_dir() / "albums.json"


def album_settings():
    return read_json(_albums_file(), {}) or {}


def _save_album_settings(album_id, **values):
    with _lock:
        settings = album_settings()
        entry = settings.setdefault(album_id, {})
        entry.update({k: v for k, v in values.items() if v is not None})
        write_private(_albums_file(), json.dumps(settings, indent=1))
        return entry


def current_album():
    settings = album_settings()
    if not settings:
        return None
    return max(settings.items(), key=lambda kv: kv[1].get("last_used", ""))[0]


def resolve_album(batch=None):
    """Map a batch name or album ID (or nothing: the most recent) to an album ID."""
    settings = album_settings()
    if batch:
        for album_id, entry in settings.items():
            if batch in (album_id, entry.get("batch")):
                return album_id
        known = ", ".join(e.get("batch", a) for a, e in settings.items()) or "none"
        raise IntakeError(f"There's no batch named '{batch}'. Batches on this computer: {known}.")
    album_id = current_album()
    if not album_id:
        raise IntakeError("No album yet. Start with sync_album and the album link.")
    return album_id


def batch_name(album_id):
    return album_settings().get(album_id, {}).get("batch") or f"album-{album_id[:10]}"


def pos(photo):
    """Album position shown to people (1-based, from the latest listing)."""
    return photo["position"] + 1 if photo.get("position") is not None else None


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


# --------------------------------------------------------------------------- sync (metadata only)

def counts(album_id):
    photos = state().photos(album_id)
    tally = {"known": len(photos), "pending": 0, "processed": 0, "review": 0, "processing": 0, "failed_pending": 0}
    for p in photos:
        tally[p["status"]] = tally.get(p["status"], 0) + 1
        if p["status"] == "pending" and p.get("attempts"):
            tally["failed_pending"] += 1
    return tally


class SetupNeeded(Exception):
    """The browser side isn't ready; carries onboarding.assess()'s stage and next steps."""

    def __init__(self, assessment):
        super().__init__(assessment["stage"])
        self.assessment = assessment


def _pending_file():
    return data_dir() / "pending-album.json"


def pending_album():
    return read_json(_pending_file())


def _remember_album(album_link, batch):
    write_private(_pending_file(), json.dumps({"album_link": album_link, "batch_name": batch, "saved_at": _now()}))


def _forget_album(album_link):
    saved = pending_album()
    if saved and saved.get("album_link") == album_link:
        os.unlink(_pending_file())


def sync(album_link, tab_id=None, batch=None, bridge_cli=None, progress=None):
    progress = progress or (lambda message: None)
    if not album_link:
        saved = pending_album()
        current = current_album()
        if saved:
            album_link, batch = saved["album_link"], batch or saved.get("batch_name")
        elif current:  # the album already in progress (the saved link is used up by its first sync)
            album_link = current
        else:
            raise IntakeError("Please give the shared album link (it starts with https://photos.google.com/share/).")
    try:
        link = album.parse_link(album_link)
    except album.AlbumError as error:
        raise IntakeError(str(error))
    if link.kind == "own-album":
        raise IntakeError("This is a photos.google.com/album/ link, which opens only for the album's owner. Open "
                          "the album from 'Shared' and copy the photos.google.com/share/ link instead.")
    _remember_album(album_link, batch)  # so setup can stop and resume with the same album
    cli = bridge.find_cli(bridge_cli)
    progress("Checking the connection to Chrome…")
    assessment = onboarding.assess(cli)
    if not assessment["ready"]:
        raise SetupNeeded(assessment)
    try:
        progress("Asking the signed-in browser which photos the album shows…")
        tab, rows = bridge.read_album(cli, link.album_id, tab_id)
    except bridge.BridgeError as error:
        if bridge.disconnected(error):
            raise SetupNeeded(onboarding.assess(cli))
        raise
    _forget_album(album_link)
    album_id = link.album_id or bridge.album_of(rows[0]["photo_link"])
    listed, skipped = [], 0
    for row in rows:
        photo_id = row["photo_id"]
        if not photo_id or not album.ID_PATTERN.match(photo_id) or bridge.album_of(row["photo_link"]) != album_id:
            skipped += 1
            continue
        listed.append({"photo_id": photo_id, "photo_url": row["photo_link"], "label": row["label"],
                       "taken_at": _fmt(bridge.label_time(row["label"]))})
    if not listed:
        raise IntakeError("The browser showed no photos for this album. Open it in grid view and let it load.")
    before = {p["photo_id"] for p in state().photos(album_id)}
    result = state().record_listing(album_id, listed, False)
    name = KEY_PATTERN.sub("-", batch.strip()).strip("-") if batch else None
    _save_album_settings(album_id, tab=tab, last_used=_now(), batch=name or batch_name(album_id))
    seen_now = {p["photo_id"] for p in listed}
    tally = counts(album_id)
    notes = [f"The browser listed {len(listed)} photo(s) visible in the album right now. Google Photos lists only "
             "the photos it has loaded on the page, so this may not be the whole album. If the album shows more "
             "photos than that, scroll to the bottom in the browser and sync again; earlier work is kept."]
    if len(rows) >= LISTING_CAP:
        notes.append(f"The browser returned its maximum of {LISTING_CAP} photos in one read, so the album is very "
                     "likely larger. Scroll further down and sync again.")
    missing = sorted(before - seen_now)
    if missing:
        notes.append(f"{len(missing)} photo(s) seen in earlier syncs weren't in this listing (not loaded on the page, "
                     "or removed from the album). They're kept.")
    if skipped:
        notes.append(f"Skipped {skipped} link(s) that weren't photos of this album.")
    return {"album_id": album_id, "batch": batch_name(album_id), "tab": tab, "listed_now": len(listed),
            "new": result.get("new"), "already_known": result.get("known"), "listing_complete": "unknown",
            **{k: v for k, v in tally.items()}, "notes": notes}


# --------------------------------------------------------------------------- one photo at a time

def _photo(album_id, photo=None, position=None):
    photos = state().photos(album_id)
    if photo:
        for p in photos:
            if p["photo_id"] == photo:
                return p, photos
        raise IntakeError(f"Photo {photo} isn't part of this album's listing. Run sync_album first.")
    try:
        position = int(position)
    except (TypeError, ValueError):
        raise IntakeError("Say which photo: photo_id (from list_pending) or its position number.")
    hits = [p for p in photos if pos(p) == position]
    if len(hits) == 1:
        return hits[0], photos
    if len(hits) > 1:
        raise IntakeError(f"More than one photo has position {position}; use its photo_id from list_pending.")
    raise IntakeError(f"There's no photo at position {position}; the album has {len(photos)} known photos.")


def pending(album_id, limit=10):
    rows = state().pending(album_id)
    return rows[:max(1, int(limit))], len(rows)


_memory = OrderedDict()  # (album, photo) -> bytes; last few images, so zooming never re-fetches


def _remember(key, data):
    _memory[key] = data
    _memory.move_to_end(key)
    while len(_memory) > 6:
        _memory.popitem(last=False)


def _download(album_id, photo, bridge_cli, progress):
    """Exactly one browser fetch for this photo (the browser returns the picture). Failures stay pending."""
    st = state()
    cli = bridge.find_cli(bridge_cli)
    if cli is None:
        raise IntakeError("The Browser Recipes connection program is missing from this extension. Reinstall the "
                          "Fairy Goodmothers extension.")
    tab = album_settings().get(album_id, {}).get("tab")
    try:
        if tab is None:
            tab, _rows = bridge.read_album(cli, album_id)
            _save_album_settings(album_id, tab=tab)
        progress(f"Getting photo {pos(photo)} from the signed-in browser…")
        data, _mime = bridge.fetch_photo(cli, tab, photo["photo_url"])
    except bridge.BridgeError as error:
        st.record_failure(album_id, photo["photo_id"], str(error))
        raise IntakeError(f"Couldn't get photo {pos(photo)}: {error}\nIt stays on the to-do list; try it "
                          "again or move on to the next pending photo.")
    folder = private_dir(private_dir(data_dir() / "cache") / album_id)
    path = folder / f"{photo['photo_id']}.img"
    write_private(path, data)
    st.record_cache(album_id, photo["photo_id"], str(path), hashlib.sha256(data).hexdigest())
    return data


def view(album_id, photo_id=None, position=None, zoom=None, retry=False, bridge_cli=None, progress=None):
    progress = progress or (lambda message: None)
    st = state()
    record, photos = _photo(album_id, photo_id, position)
    key = (album_id, record["photo_id"])
    if record["status"] in ("processed", "review"):
        if not retry:
            raise IntakeError(f"Photo {pos(record)} is already done (decision: {record.get('decision')}). "
                              "Pass retry=true only if it must be looked at again; that reopens it.")
        st.reopen(album_id, record["photo_id"], keep_cache=False)
        _memory.pop(key, None)
        record, photos = _photo(album_id, record["photo_id"])
    elif retry:
        st.reopen(album_id, record["photo_id"], keep_cache=False)
        _memory.pop(key, None)
    try:
        box = imaging.region_box(zoom)
    except imaging.ImageError as error:
        raise IntakeError(str(error))
    data = _memory.get(key)
    if data is None:
        path = st.cached(album_id, record["photo_id"])
        if path:
            with open(path, "rb") as handle:
                data = handle.read()
        else:
            data = _download(album_id, record, bridge_cli, progress)
        _remember(key, data)
    try:
        shown, mime = imaging.prepare(data, VIEW_EDGE, box)
    except imaging.ImageError as error:
        raise IntakeError(f"Photo {pos(record)}: {error}")
    return record, len(photos), shown, mime, imaging.decode_codes(data)


# --------------------------------------------------------------------------- observations

def _clean(value):
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise IntakeError("Field values must be text.")
    return " ".join(value.split())


def _field_list(values, label):
    values = values or []
    bad = [v for v in values if v not in ITEM_FIELDS]
    if bad:
        raise IntakeError(f"{label} can only name these fields: {', '.join(ITEM_FIELDS)}.")
    return list(dict.fromkeys(values))


def item_key_for(fields, provided, position):
    if provided:
        key = KEY_PATTERN.sub("-", provided.strip()).strip("-")
    elif fields.get("inventory_number"):
        key = "inv-" + KEY_PATTERN.sub("-", fields["inventory_number"]).strip("-")
    else:
        raise IntakeError("For decision 'item', give the item's inventory_number or an item_key (for a dress whose "
                          "number isn't visible in this photo, reuse the key of the tag photo you linked it to).")
    if not key:
        raise IntakeError("item_key must contain letters or numbers.")
    return key


def observe(album_id, args, corrected=False):
    """Save what was seen in one photo. The photo is marked done in the same transaction (save_decision)."""
    st = state()
    record, _photos = _photo(album_id, args.get("photo_id"), args.get("position"))
    photo_type = args.get("photo_type")
    if photo_type is not None and photo_type not in PHOTO_TYPES:
        raise IntakeError(f"photo_type must be one of {', '.join(PHOTO_TYPES)}.")
    decision = args.get("decision")
    if decision == "no_inventory":  # the earlier name
        decision = "not_processable"
    if decision is None:
        decision = "item" if photo_type == "both_tags" else "not_processable"
    if decision not in DECISIONS:
        raise IntakeError("decision must be 'item' (the photo shows both tags), 'not_processable' (any other photo) "
                          "or 'needs_review' (a person must decide).")
    if decision == "item" and photo_type != "both_tags" and not corrected:
        raise IntakeError(ONLY_BOTH_TAGS)
    if decision == "not_processable" and photo_type == "both_tags":
        raise IntakeError("A photo that shows both tags is an 'item', or 'needs_review' if a person must decide.")
    if decision != "needs_review" and not corrected and not st.cached(album_id, record["photo_id"]):
        raise IntakeError(f"Photo {pos(record)} hasn't been looked at yet. View it with view_photo first, "
                          "or save decision 'needs_review' if it can't be loaded.")
    fields = {f: _clean(args[f]) for f in ITEM_FIELDS if f in args and _clean(args[f])}
    sources = args.get("field_sources") or {}
    if not isinstance(sources, dict) or any(k not in ITEM_FIELDS for k in sources):
        raise IntakeError(f"field_sources maps field names ({', '.join(ITEM_FIELDS)}) to text.")
    other = args.get("other_observations") or {}
    if not isinstance(other, dict):
        raise IntakeError("other_observations must map short names to text.")
    observation = {
        "fields": fields,
        "uncertain_fields": _field_list(args.get("uncertain_fields"), "uncertain_fields"),
        "unreadable_fields": _field_list(args.get("unreadable_fields"), "unreadable_fields"),
        "field_sources": {k: _clean(v) for k, v in sources.items() if _clean(v)},
        "other_observations": {re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_")[:40]: _clean(v)
                               for k, v in other.items() if _clean(v)},
        "note": _clean(args.get("note")),
        "photo_type": photo_type or ("other" if decision == "not_processable" else None),
        "position_when_saved": pos(record),
        "saved_at": _now(),
    }
    if decision == "item" or (decision == "needs_review" and (args.get("item_key") or fields.get("inventory_number"))):
        role = args.get("role", "tag" if fields else "overall")
        shows_number = photo_type == "both_tags" and fields.get("inventory_number")
        association = args.get("association", "confirmed" if shows_number else "uncertain")
        if role not in ROLES:
            raise IntakeError(f"role must be one of {', '.join(ROLES)}.")
        if association not in ASSOCIATIONS:
            raise IntakeError("association must be 'confirmed' or 'uncertain'.")
        key = item_key_for(fields, args.get("item_key"), pos(record))
        observation.update(item_key=key, role=role, association=association, basis=_clean(args.get("basis")))
    if corrected:
        observation["corrected_by_volunteer"] = True
    try:
        st.save_decision(album_id, record["photo_id"], STORED_DECISION.get(decision, decision), observation,
                         source="user" if corrected else "agent")
    except _lease_lost() as error:  # noqa: B030 — tuple of exception classes from the state module
        raise IntakeError(f"Another Claude session is working on photo {pos(record)} right now ({error}). "
                          "Move on to another pending photo.")
    if observation.get("item_key"):
        st.save_item(album_id, observation["item_key"], item_fields(album_id, observation["item_key"]))
    _save_album_settings(album_id, last_used=_now())
    return record, observation


def _merge_observations(observations):
    """Combine the current observations of one item's photos (album order) into its fields.

    Volunteer corrections win. Otherwise the first reading of a field is kept and a different reading
    from another photo is recorded as a conflict for a person to check.
    """
    ordered = sorted(observations, key=lambda o: (not o[1].get("corrected_by_volunteer"), o[0]))
    merged, conflicts, corrected = {}, [], set()
    uncertain, unreadable, sources, other, notes = [], [], {}, {}, []
    for position, obs in ordered:
        for field, value in (obs.get("fields") or {}).items():
            old = merged.get(field)
            if not old:
                merged[field] = value
                if obs.get("corrected_by_volunteer"):
                    corrected.add(field)
            elif old != value and (field not in corrected or obs.get("corrected_by_volunteer")):
                conflicts.append(f"{field}: '{old}' vs '{value}' (photo {position})")
        uncertain += obs.get("uncertain_fields") or []
        unreadable += obs.get("unreadable_fields") or []
        for field, text in (obs.get("field_sources") or {}).items():
            sources.setdefault(field, text)
        for name, text in (obs.get("other_observations") or {}).items():
            other.setdefault(name, text)
        if obs.get("note"):
            notes.append(obs["note"])
    merged.update(uncertain_fields=[f for f in dict.fromkeys(uncertain)],
                  unreadable_fields=[f for f in dict.fromkeys(unreadable) if not merged.get(f)],
                  field_sources=sources, other_observations=other, notes=list(dict.fromkeys(notes)),
                  conflicts=list(dict.fromkeys(conflicts)))
    return merged


def item_fields(album_id, key):
    observations = [(pos(p) or 10 ** 6, p["observation"]) for p in state().photos(album_id)
                    if p.get("item_key") == key and p.get("observation")]
    return _merge_observations(observations)


# --------------------------------------------------------------------------- review and CSV

def _items_with_photos(album_id):
    photos = {p["photo_id"]: p for p in state().photos(album_id)}
    items = []
    for item in state().items(album_id):
        linked = []
        for ref in item.get("photos", []):
            p = photos.get(ref["photo_id"])
            if not p:
                continue
            obs = p.get("observation") or {}
            linked.append({"photo": p, "role": ref.get("role") or obs.get("role", "other"),
                           "association": obs.get("association", "uncertain"), "basis": obs.get("basis", ""),
                           "decision": p.get("decision")})
        linked.sort(key=lambda l: pos(l["photo"]) or 10 ** 6)
        fields = _merge_observations([(pos(l["photo"]) or 10 ** 6, l["photo"]["observation"])
                                      for l in linked if l["photo"].get("observation")])
        if linked:
            items.append({"item_key": item["item_key"], "fields": fields, "photos": linked})
    items.sort(key=lambda i: min([pos(l["photo"]) or 10 ** 6 for l in i["photos"] if l["role"] == "tag"]
                                 or [pos(l["photo"]) or 10 ** 6 for l in i["photos"]] or [10 ** 6]))
    return items, list(photos.values())


def review(album_id):
    items, photos = _items_with_photos(album_id)
    numbers, warnings = {}, []
    summaries = []
    for item in items:
        fields = item["fields"]
        if fields.get("inventory_number"):
            numbers.setdefault(fields["inventory_number"], []).append(item["item_key"])
        summaries.append({
            "item_key": item["item_key"], **{f: fields.get(f, "") for f in ITEM_FIELDS},
            "photos": [{"position": pos(l["photo"]), "role": l["role"], "association": l["association"],
                        "decision": l["decision"]} for l in item["photos"]],
            "uncertain_fields": fields.get("uncertain_fields", []), "conflicts": fields.get("conflicts", []),
            "blank_fields": [f for f in ITEM_FIELDS if not fields.get(f)
                             and f not in fields.get("unreadable_fields", [])]})
    for number, keys in numbers.items():
        if len(keys) > 1:
            warnings.append(f"Inventory number {number} is on more than one item: {', '.join(keys)}.")
    tally = counts(album_id)
    return {"album_id": album_id, "batch": batch_name(album_id), "items": summaries, **tally,
            "needs_review": [{"position": pos(p), "note": (p.get("observation") or {}).get("note", "")}
                             for p in photos if p["status"] == "review"],
            "failed_downloads": [{"position": pos(p), "attempts": p.get("attempts"),
                                  "last_error": p.get("last_error")} for p in photos
                                 if p["status"] == "pending" and p.get("attempts")],
            "not_processable": not_processable(photos),
            "warnings": warnings}


def not_processable(photos):
    """Photos routed away from the inventory, with what they show, for the volunteer's list."""
    listed = []
    for p in sorted((p for p in photos if p.get("decision") == STORED_DECISION["not_processable"]),
                    key=lambda p: pos(p) or 10 ** 6):
        obs = p.get("observation") or {}
        kind = obs.get("photo_type") or "other"
        listed.append({"position": pos(p), "photo_type": kind, "shows": PHOTO_TYPE_TEXT.get(kind, kind),
                       "inventory_number": (obs.get("fields") or {}).get("inventory_number", ""),
                       "note": obs.get("note", "")})
    return listed


def inventory_rows(album_id):
    items, _photos = _items_with_photos(album_id)
    numbers = {}
    for item in items:
        number = item["fields"].get("inventory_number")
        if number:
            numbers[number] = numbers.get(number, 0) + 1
    obs_keys = []
    for item in items:
        for key in item["fields"].get("other_observations", {}):
            if key not in obs_keys:
                obs_keys.append(key)
    rows = []
    for item in items:
        fields = item["fields"]
        by_role = {r: [l for l in item["photos"] if l["role"] == r] for r in ROLES}
        tag = by_role["tag"][0]["photo"] if by_role["tag"] else None
        overall = by_role["overall"][0]["photo"] if by_role["overall"] else None
        flags = []
        for link in item["photos"]:
            if link["decision"] == "needs_review":
                flags.append(f"photo {pos(link['photo'])} marked for a person to review")
            elif link["association"] == "uncertain":
                flags.append(f"photo {pos(link['photo'])} ({link['role']}) linked by "
                             f"{link['basis'] or 'appearance'}; please confirm")
        if not fields.get("inventory_number"):
            flags.append("inventory number not read")
        elif numbers.get(fields["inventory_number"], 0) > 1:
            flags.append("inventory number appears on more than one item")
        if fields.get("uncertain_fields"):
            flags.append("check " + ", ".join(fields["uncertain_fields"]))
        if fields.get("unreadable_fields"):
            flags.append("not readable in photos: " + ", ".join(fields["unreadable_fields"]))
        flags += ["conflicting readings: " + c for c in fields.get("conflicts", [])]
        row = {f: fields.get(f, "") for f in ITEM_FIELDS}
        row.update({
            "donation_batch": batch_name(album_id),
            "tag_photo_url": tag.get("photo_url", "") if tag else "",
            "tag_photo_taken": tag.get("taken_at", "") if tag else "",
            "overall_photo_url": overall.get("photo_url", "") if overall else "",
            "review_note": "; ".join(flags),
            "item_key": item["item_key"],
            "photo_links": " ".join(l["photo"].get("photo_url", "") for l in item["photos"]
                                    if l["photo"].get("photo_url")),
            "tag_photo_positions": " ".join(str(pos(l["photo"])) for l in by_role["tag"]),
            "overall_photo_positions": " ".join(str(pos(l["photo"])) for l in by_role["overall"]),
            "other_photo_positions": " ".join(str(pos(l["photo"]))
                                              for l in by_role["detail"] + by_role["other"]),
            "photo_association": ("uncertain" if any(l["association"] == "uncertain" or l["decision"] == "needs_review"
                                                     for l in item["photos"]) else
                                  "confirmed" if item["photos"] else "none"),
            "uncertain_fields": " ".join(fields.get("uncertain_fields", [])),
            "field_sources": "; ".join(f"{k}: {v}" for k, v in fields.get("field_sources", {}).items()),
            "observation_note": " | ".join(fields.get("notes", [])),
        })
        for key in obs_keys:
            row["obs_" + key] = fields.get("other_observations", {}).get(key, "")
        rows.append(row)
    columns = list(BASE_COLUMNS) + list(DETAIL_COLUMNS) + ["obs_" + k for k in obs_keys]
    return rows, columns


def _safe_cell(value):
    text = "" if value is None else str(value)
    if text[:1] in ("=", "@", "\t", "\r") or (text[:1] in ("+", "-") and not re.match(r"^[+-]?[\d.]+$", text)):
        return "'" + text
    return text


def write_csv(path, rows, columns):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_safe_cell(row.get(c, "")) for c in columns])
    write_private(path, out.getvalue())


def write_workbook(path, rows, columns, tally):
    """Write the .xlsx next to the CSV. Returns (summary or None, warnings): the CSV stands even if this fails."""
    complete = tally["pending"] == 0 and tally["review"] == 0 and tally.get("processing", 0) == 0
    description = ("Covers only the photos the browser had loaded when the album was synced. "
                   + ("All of those photos were decided." if complete else
                      f"PARTIAL: {tally['pending']} photo(s) still to do and {tally['review']} waiting for a person."))
    header, values = workbook.from_dicts(rows, columns)
    try:
        return workbook.save(path, header, values, description, writer=write_private), []
    except (workbook.WorkbookError, OSError) as error:
        return None, [f"The workbook couldn't be written ({error}); the CSV has every row."]


def _with_workbook(result, path, rows, columns, tally):
    book, warnings = write_workbook(path, rows, columns, tally)
    result.setdefault("warnings", [])
    result["warnings"] = list(result["warnings"]) + warnings
    if book:
        result.update(workbook=book["file"], primary_file=book["file"], rows_to_check=book["rows_to_check"],
                      rows_without_flags=book["rows_without_flags"])
    else:
        result.update(workbook=None, primary_file=result["file"])
    return result


def load_enrichment():
    try:
        module = importlib.import_module("enrichment")
    except ImportError as error:
        raise EnrichmentUnavailable(f"The retailer lookup module (enrichment.py) couldn't be loaded: {error}")
    if not callable(getattr(module, "enrich_items", None)):
        raise EnrichmentUnavailable("enrichment.py has no enrich_items(items) function.")
    return module


def _fingerprint(module):
    try:
        with open(module.__file__, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except (OSError, TypeError, AttributeError):
        return "unknown"


class _Job:
    def __init__(self, module, rows, digest):
        self.digest = digest
        self.started = time.time()
        self.result = None
        self.error = None
        self.done = threading.Event()
        threading.Thread(target=self._run, args=(module, rows), name="enrichment", daemon=True).start()

    def _run(self, module, rows):
        try:
            with contextlib.redirect_stdout(sys.stderr):
                self.result = module.enrich_items(copy.deepcopy(rows))
        except BaseException as error:  # noqa: BLE001
            self.error = f"{type(error).__name__}: {error}"
        finally:
            self.done.set()


_JOBS = {}


def check_enriched(inputs, outputs):
    """Enforce the enrich_items contract: same rows, same order, inputs unchanged, only new string columns."""
    if not isinstance(outputs, list) or len(outputs) != len(inputs):
        raise IntakeError("The retailer lookup returned a different number of rows than it was given; the "
                          "inventory file was not written.")
    rows, restored = [], 0
    for source, result in zip(inputs, outputs):
        if not isinstance(result, dict):
            raise IntakeError("The retailer lookup returned something other than rows.")
        row = dict(source)
        restored += sum(1 for k, v in source.items() if result.get(k, v) != v)
        for key, value in result.items():
            if key not in row:
                row[str(key)] = ("" if value is None else value if isinstance(value, str) else
                                 json.dumps(value) if isinstance(value, (list, dict)) else str(value))
        rows.append(row)
    warnings = [f"The retailer lookup tried to change {restored} observed value(s); the observed values were kept."] \
        if restored else []
    return rows, warnings


def build(album_id, enrich=True, wait_seconds=45, progress=None):
    progress = progress or (lambda message: None)
    rows, columns = inventory_rows(album_id)
    tally = counts(album_id)
    if not rows:
        raise IntakeError("No dresses recorded yet. Look at the pending photos and save observations first.")
    name = batch_name(album_id)
    folder = private_dir(data_dir() / "inventory")
    observed_path = folder / f"{name}-observed.csv"
    write_csv(observed_path, rows, columns)
    complete = tally["pending"] == 0 and tally["review"] == 0 and tally.get("processing", 0) == 0
    result = {"batch": name, "rows": len(rows), "observed_file": str(observed_path.resolve()),
              "photos_known": tally["known"], "photos_pending": tally["pending"], "photos_needing_review":
              tally["review"], "photos_done": tally["processed"],
              "coverage": ("all known photos decided" if complete else "PARTIAL: some known photos are not decided"),
              "listing_complete": "unknown (only the photos the browser had loaded are known)",
              "not_processable": not_processable(state().photos(album_id))}
    if not enrich:
        result.update(status="done", file=result["observed_file"], enriched=False, columns=len(columns))
        return _with_workbook(result, folder / f"{name}-observed.xlsx", rows, columns, tally)
    module = load_enrichment()
    digest = hashlib.sha256((json.dumps(rows, sort_keys=True) + _fingerprint(module)).encode()).hexdigest()
    cache_path = folder / f"{name}-enrichment.json"
    cache = read_json(cache_path) or {}
    if cache.get("digest") == digest:
        enriched, warnings = cache["rows"], cache.get("warnings", [])
    else:
        with _lock:
            job = _JOBS.get(album_id)
            if job is None or job.digest != digest:
                job = _JOBS[album_id] = _Job(module, rows, digest)
        deadline = time.time() + max(0.0, min(float(wait_seconds), 55))
        while not job.done.is_set() and time.time() < deadline:
            progress(f"Looking up retailer details for {len(rows)} item(s)… {int(time.time() - job.started)}s")
            job.done.wait(min(5, max(0.05, deadline - time.time())))
        if not job.done.is_set():
            result.update(status="working", seconds_so_far=int(time.time() - job.started))
            return result
        if job.error:
            raise IntakeError(f"The retailer lookup stopped with an error ({job.error}). The file without retailer "
                              f"details is at {result['observed_file']}.")
        enriched, warnings = check_enriched(rows, job.result)
        write_private(cache_path, json.dumps({"digest": digest, "rows": enriched, "warnings": warnings,
                                              "finished_at": _now()}, ensure_ascii=False))
    added = []
    for row in enriched:
        for key in row:
            if key not in columns and key not in added:
                added.append(key)
    final_path = folder / f"{name}-inventory.csv"
    write_csv(final_path, enriched, columns + added)
    statuses = {}
    for column in added:
        if column.endswith("status"):
            tallies = {}
            for row in enriched:
                value = str(row.get(column, "")) or "(blank)"
                tallies[value] = tallies.get(value, 0) + 1
            statuses[column] = dict(sorted(tallies.items(), key=lambda kv: -kv[1])[:6])
    result.update(status="done", file=str(final_path.resolve()), enriched=True, columns=len(columns) + len(added),
                  retailer_columns_added=len(added), retailer_status_counts=statuses, warnings=warnings)
    return _with_workbook(result, folder / f"{name}-inventory.xlsx", enriched, columns + added, tally)


# --------------------------------------------------------------------------- Google Sheets directions

SHEET_DIRECTIONS_TEMPLATE = """\
# Inventory spreadsheet directions

These are your own directions for putting new dresses into the charity's inventory spreadsheet.
Claude reads them every time and follows them. Edit them whenever the spreadsheet changes.

## The spreadsheet (from earlier runs on the charity's file)

- File: the Excel file "Copy of FG Dress Inventory as of 10-31-2026" in Google Drive. Claude downloads
  it unconverted, writes an updated copy, and you upload that copy with Manage versions, Upload new version.
- Tab: 2023-26 Dress Inventory
- Tag number column (the key): Inv Number
- Size: column B, written "Size (B)". The tab has two columns headed "Size"; column I is part of a small
  summary table beside the data, so nothing is ever written there.
- What Claude writes: Inv Number and Size (B) for new dresses, and a blank Size (B) in rows that
  already exist. Nothing else: no colors, year or source.
- Only the 2023-26 tab is checked for dresses already there, not the Removed tabs.
- No photo links in the spreadsheet.

## Still to decide (Claude asks once; tell it to write your answer here)

- Are dress numbers ever reused (and is a season or batch part of the key)?

## Always

- If a tag number matches more than one row, it goes on your review list. Existing values, formulas
  and notes are never changed. Claude shows you every addition and conflict before writing.
- Dresses marked Check stay out until a person has looked at them.
"""


def sheet_directions():
    """Return (path, text, created): the volunteer-editable directions file in the inventory folder."""
    path = data_dir() / "Google Sheets directions.md"
    created = False
    if not path.exists():
        write_private(path, SHEET_DIRECTIONS_TEMPLATE)
        created = True
    return path, path.read_text(encoding="utf-8"), created


def latest_inventory_file(suffix=".csv"):
    folder = data_dir() / "inventory"
    files = sorted(folder.glob("*-inventory" + suffix), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    return str(files[-1].resolve()) if files else None
