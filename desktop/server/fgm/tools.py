"""The Fairy Goodmothers tools Claude Desktop sees, and the workflow instructions that go with them."""
import base64
import os
import platform

from . import __version__, bridge, imaging, intake, onboarding
from .mcp import Prompt, Tool, ToolError, text_result

INSTRUCTIONS = """\
Fairy Goodmothers donation intake. A volunteer gives you a shared Google Photos album of donated dresses; you \
record what each photo's tags say and return a private inventory workbook (.xlsx, with the same rows also saved as \
a CSV). Work is saved photo by photo, so any session can stop and a later one continues where it left off.

Start with sync_album and the album link, even if nothing else is set up yet: it saves the link and, if the browser \
side isn't ready, returns the next setup step for this volunteer (install Browser Recipes from the Chrome Web Store, \
approve the connection, switch it on, allow photos.google.com). Walk them through one step at a time in plain words, \
give store links exactly as returned (never make one up), call check_setup after each step, and once it's ready call \
sync_album again (no link needed). connect_browser changes files on the volunteer's computer: call it first without \
confirm, explain what it shows, and use confirm=true only after the volunteer says yes. If setup reports that the \
publisher is pending, say so plainly and stop; there is no workaround.

Workflow once ready:
1. sync_album reads the photo list from the volunteer's signed-in Chrome and adds new photos to the to-do list; \
earlier work is kept.
2. list_pending, then for each pending photo: view_photo (zoom in to read small tag text), then save_observation \
right away, before viewing the next photo. A photo counts as done only once its observation is saved.
   - decision "item": the photo shows a donated dress or its tags. Give the printed values you can read \
(inventory_number, style, tagged_color, us_size, retail_id, code128_value, tag_qr_url) and the item_key that ties \
photos of the same dress together (defaults to the inventory number). role: tag / overall / detail / other. \
association "confirmed" only when this photo itself shows that item's inventory number or tag; otherwise \
"uncertain" with a short basis such as "taken right after the tag photo, same fabric".
   - decision "no_inventory": nothing to record (e.g. a rack or a blurry duplicate). Say why in note.
   - decision "needs_review": a person has to decide (two dresses in one shot, unreadable tag, photo won't load).
   Never guess or invent a value; leave it blank, list doubtful readings in uncertain_fields and illegible ones in \
unreadable_fields.
   Where the Fairy Goodmothers plugin's photo-reader agent is available (Cowork), follow its inventory skill \
instead: the reader views each photo and you save the observation it returns.
3. If a photo fails to load, it stays pending; move on and retry it later.
4. review_batch, then build_inventory_csv (call again while it says "working"). Give the volunteer the workbook \
path first: its Inventory tab has one short row per dress, and its Metadata tab keeps every column. Report the \
number of rows, how many rows say Check, how many photos are done / pending / need review, and that the photo list \
only covers photos the browser had loaded. "No flags" only means nothing was marked doubtful; don't call it \
verified. Never call the inventory complete while photos are pending or need review.
5. To put the results into the charity's Google Sheet, call sheet_directions and follow the volunteer's own \
directions with the Google Sheets connector, showing proposed changes before writing.

Privacy: photo and album links work like the album share link. Don't quote links, file contents, or album IDs in \
chat unless the volunteer asks. Refer to photos by position number.
"""

FIELD_DESCRIPTIONS = {
    "inventory_number": "Fairy Goodmothers inventory number from its tag.",
    "style": "Style name or number as printed on the retail tag.",
    "tagged_color": "Color as printed on the tag (not your own description).",
    "us_size": "US size as printed on the tag.",
    "retail_id": "Retailer item/ID number printed on the tag.",
    "code128_value": "Text printed under the tag's barcode.",
    "tag_qr_url": "URL encoded in the tag's QR code, only if printed or machine-read by view_photo.",
}


def _album(args):
    name = args.get("batch")
    try:
        return intake.resolve_album(name if isinstance(name, str) and name.strip() else None)
    except intake.IntakeError as error:
        raise ToolError(str(error))


def _guard(fn):
    def wrapped(args, ctx):
        try:
            return fn(args, ctx)
        except intake.IntakeError as error:
            raise ToolError(str(error))
        except bridge.BridgeError as error:
            raise ToolError(str(error))
        except intake.EnrichmentUnavailable as error:
            raise ToolError(f"{error}\nThe inventory file without retailer details can still be made with "
                            "build_inventory_csv and enrich=false.")
    return wrapped


def _bridge_cli():
    return os.environ.get("BROWSER_RECIPES_BIN")


# --------------------------------------------------------------------------- handlers

def _setup_text(assessment, intro):
    lines = [intro]
    lines += [f"{n}. {step}" for n, step in enumerate(assessment["steps"], 1)]
    if assessment.get("consent_needed"):
        lines.append("Call connect_browser (without confirm) to show the volunteer exactly what it changes, and "
                     "call it again with confirm=true only after they say yes.")
    if not assessment.get("blocker"):
        lines.append("When the volunteer says a step is done, call check_setup again; once it says ready, call "
                     "sync_album (the album link is saved, so it can be left out).")
    return "\n".join(lines)


def check_setup(args, ctx):
    data = intake.data_dir()
    problems = []
    try:
        intake.private_dir(data)
        writable = os.access(data, os.W_OK)
    except OSError:
        writable = False
    if not writable:
        problems.append(f"The inventory folder {data} can't be written. Choose another folder in the extension "
                        "settings.")
    try:
        intake.state()
        tracker = "ready"
    except intake.IntakeError as error:
        tracker = str(error)
        problems.append(tracker)
    try:
        module = intake.load_enrichment()
        enrichment = f"ready ({os.path.basename(getattr(module, '__file__', 'enrichment.py'))})"
    except intake.EnrichmentUnavailable as error:
        enrichment = f"not available: {error}"
        problems.append(enrichment)
    try:
        browser = onboarding.assess(bridge.find_cli(_bridge_cli()))
    except bridge.BridgeError as error:
        browser = {"stage": "connection_program_missing", "ready": False, "blocker": True, "steps": [str(error)]}
    tool = imaging.backend()
    saved = intake.pending_album()
    report = {"ready": not problems and browser["ready"], "version": __version__,
              "python": platform.python_version(), "inventory_folder": str(data),
              "inventory_folder_writable": writable, "progress_tracker": tracker, "retailer_lookup": enrichment,
              "browser": {k: browser.get(k) for k in ("stage", "ready", "blocker", "steps", "store_url",
                                                      "consent_needed")},
              "image_tool": tool or "none",
              "barcode_reader": "available" if imaging.decode_codes(b"") is not None else "not installed",
              "saved_album_link": bool(saved), "problems": problems}
    if report["ready"]:
        lines = ["Ready." + (" An album link is saved from earlier: call sync_album to continue with it."
                             if saved else "")]
    elif browser["ready"]:
        lines = ["Not ready yet:"] + [f"- {p}" for p in problems]
    else:
        lines = [_setup_text(browser, "Browser setup (stage: " + browser["stage"] + "):")]
        lines += [f"- {p}" for p in problems]
    lines += [f"Inventory folder: {data}", f"Retailer lookup: {enrichment}",
              f"Image tool: {tool or 'none (photos show at normal size; zoom needs sips, ImageMagick or Pillow)'}"]
    return text_result("\n".join(lines), structured=report)


check_setup = _guard(check_setup)


@_guard
def connect_browser(args, ctx):
    ident = onboarding.identity()
    try:
        if not args.get("confirm"):
            steps = onboarding.plan(ident)
            if steps["already_current"]:
                return text_result("The browser connection is already set up and up to date. Call check_setup.",
                                   structured={"status": "already_connected", **steps})
            return text_result(onboarding.describe(steps) + "\n\nAsk the volunteer whether that's OK. Only if "
                               "they agree, call connect_browser again with confirm=true.",
                               structured={"status": "needs_consent", **steps})
        done = onboarding.connect(ident)
    except onboarding.SetupError as error:
        raise ToolError(str(error))
    text = ["Connected: Chrome can now start the Browser Recipes connection program for the Browser Recipes "
            "extension only." + (f" The previous connection file was backed up to {done['backup']}."
                                 if done["backup"] else ""),
            "Next, the volunteer: " + onboarding.ALLOW_PROGRAMS,
            "Then call check_setup."]
    return text_result("\n".join(text), structured={"status": "connected", **done})


@_guard
def sheet_directions(args, ctx):
    path, text, created = intake.sheet_directions()
    latest = intake.latest_inventory_file()
    lines = [("I created the volunteer's Google Sheets directions file from the starting template: " if created
              else "The volunteer's Google Sheets directions (they can edit this file any time): ") + str(path),
             "", text.strip(), ""]
    book = intake.latest_inventory_file(".xlsx")
    lines.append(f"Latest inventory CSV: {latest}" if latest else "No inventory CSV has been built yet.")
    if book:
        lines.append(f"Latest inventory workbook (for people to read; use the CSV for Sheet updates): {book}")
    lines.append("Use the Google Sheets connector to make the changes; show the proposed additions and conflicts and "
                 "get the volunteer's OK before writing. If the Sheets connector isn't available, say so.")
    return text_result("\n".join(lines), structured={"directions_file": str(path), "created": created,
                                                     "inventory_csv": latest, "inventory_workbook": book})


@_guard
def sync_album(args, ctx):
    link = args.get("album_link")
    if link is not None and (not isinstance(link, str) or not link.strip()):
        raise ToolError("album_link must be the shared album link from Google Photos.")
    tab = args.get("browser_tab_id")
    if tab is not None and not isinstance(tab, int):
        raise ToolError("browser_tab_id must be a whole number from Browser Recipes.")
    try:
        result = intake.sync(link, tab, args.get("batch_name"), _bridge_cli(), ctx.progress)
    except intake.SetupNeeded as needed:
        assessment = needed.assessment
        intro = ("I saved the album link. Before I can read the album, Chrome needs one more thing set up:"
                 if not assessment.get("blocker") else "I saved the album link, but setup can't continue yet:")
        return text_result(_setup_text(assessment, intro), is_error=bool(assessment.get("blocker")),
                           structured={"status": "setup_needed", **{k: assessment.get(k) for k in (
                               "stage", "blocker", "steps", "store_url", "consent_needed")}})
    text = [f"Batch '{result['batch']}': the browser listed {result['listed_now']} photo(s) now "
            f"({result['new']} new, {result['already_known']} already known).",
            f"Known photos: {result['known']}. Done: {result['processed']}. Need review: {result['review']}. "
            f"To do: {result['pending']}" + (f" (including {result['failed_pending']} that failed to load before)"
                                              if result["failed_pending"] else "") + "."]
    text += [f"Note: {n}" for n in result["notes"]]
    if result["pending"]:
        text.append("Next: list_pending, then view_photo and save_observation one photo at a time.")
    return text_result("\n".join(text), structured=result)


@_guard
def list_pending(args, ctx):
    album_id = _album(args)
    rows, total = intake.pending(album_id, args.get("limit", 10))
    tally = intake.counts(album_id)
    lines = [f"{total} photo(s) to do; {tally['processed']} done; {tally['review']} need review."]
    for p in rows:
        extra = f" — failed {p['attempts']}x before: {p['last_error']}" if p.get("attempts") else ""
        lines.append(f"- photo {intake.pos(p)} (photo_id {p['photo_id']})"
                     + (f", taken {p['taken_at']}" if p.get("taken_at") else "") + extra)
    if total > len(rows):
        lines.append(f"…and {total - len(rows)} more.")
    structured = {"pending_total": total, **tally,
                  "photos": [{"photo_id": p["photo_id"], "position": intake.pos(p), "taken_at": p.get("taken_at"),
                              "attempts": p.get("attempts"), "last_error": p.get("last_error")} for p in rows]}
    return text_result("\n".join(lines), structured=structured)


@_guard
def view_photo(args, ctx):
    album_id = _album(args)
    record, total, data, mime, codes = intake.view(album_id, args.get("photo_id"), args.get("position"),
                                                   args.get("zoom"), bool(args.get("retry")), _bridge_cli(),
                                                   ctx.progress)
    lines = [f"Photo {intake.pos(record)} of {total} known (photo_id {record['photo_id']})"
             + (f", taken {record['taken_at']}" if record.get("taken_at") else "")
             + (f", zoomed to {args.get('zoom')}" if args.get("zoom") else "") + "."]
    if codes:
        lines.append("Machine-read codes: " + "; ".join(f"{c['format']}: {c['text']}" for c in codes)
                     + " (source: machine-decoded).")
    lines.append("Next: save_observation for this photo before viewing another.")
    return text_result("\n".join(lines), images=[(base64.b64encode(data).decode("ascii"), mime)],
                       structured={"photo_id": record["photo_id"], "position": intake.pos(record),
                                   "taken_at": record.get("taken_at"), "codes": codes or []})


@_guard
def save_observation(args, ctx):
    album_id = _album(args)
    record, observation = intake.observe(album_id, args, corrected=bool(args.get("corrected_by_volunteer")))
    tally = intake.counts(album_id)
    text = [f"Saved photo {intake.pos(record)} as {args.get('decision')}"
            + (f" (item {observation['item_key']}, {observation['role']}, {observation['association']})"
               if observation.get("item_key") else "") + ".",
            f"To do: {tally['pending']}. Done: {tally['processed']}. Need review: {tally['review']}."]
    return text_result("\n".join(text), structured={"photo_id": record["photo_id"], "position": intake.pos(record),
                                                    "decision": args.get("decision"),
                                                    "item_key": observation.get("item_key"), **tally})


@_guard
def review_batch(args, ctx):
    report = intake.review(_album(args))
    lines = [f"Batch '{report['batch']}': {report['known']} known photos — {report['processed']} done, "
             f"{report['pending']} to do, {report['review']} need review. {len(report['items'])} item(s)."]
    for item in report["items"]:
        photos = ", ".join(f"{p['position']} {p['role']}{'?' if p['association'] == 'uncertain' else ''}"
                           for p in item["photos"]) or "no photos"
        flags = []
        if item["uncertain_fields"]:
            flags.append("check " + ", ".join(item["uncertain_fields"]))
        if item["conflicts"]:
            flags.append("conflicts: " + "; ".join(item["conflicts"]))
        lines.append(f"- {item['item_key']}: #{item['inventory_number'] or '?'} {item['style']} "
                     f"{item['tagged_color']} US {item['us_size'] or '?'} | photos {photos}"
                     + (f" | {' | '.join(flags)}" if flags else ""))
    if report["needs_review"]:
        lines.append("Need a person: " + ", ".join(f"photo {r['position']}" + (f" ({r['note']})" if r["note"] else "")
                                                  for r in report["needs_review"]))
    if report["failed_downloads"]:
        lines.append("Failed to load (still to do): " + ", ".join(f"photo {r['position']}"
                                                                 for r in report["failed_downloads"]))
    lines += [f"Warning: {w}" for w in report["warnings"]]
    lines.append("('?' marks an uncertain photo link.)")
    return text_result("\n".join(lines), structured=report)


@_guard
def build_inventory_csv(args, ctx):
    result = intake.build(_album(args), enrich=args.get("enrich", True), wait_seconds=args.get("wait_seconds", 45),
                          progress=ctx.progress)
    if result["status"] == "working":
        return text_result(f"Still looking up retailer details ({result['seconds_so_far']}s so far). Call "
                           "build_inventory_csv again to keep waiting.", structured=result)
    text = []
    if result.get("workbook"):
        text += [f"Inventory workbook (open this): {result['workbook']}",
                 f"  Inventory tab: {result['rows']} row(s), one per dress; {result['rows_to_check']} say Check, "
                 f"{result['rows_without_flags']} say No flags (nothing marked doubtful; not a verification).",
                 f"  Metadata tab: all {result['columns']} columns for the same rows, every value kept as text."]
    text += [f"CSV (same rows, all columns): {result['file']}",
             f"Photos: {result['photos_done']} done, {result['photos_pending']} to do, "
             f"{result['photos_needing_review']} need review — {result['coverage']}.",
             "The photo list covers only photos the browser had loaded when synced."]
    if result.get("enriched"):
        text.append(f"Retailer lookup added {result['retailer_columns_added']} column(s).")
        for column, tallies in result.get("retailer_status_counts", {}).items():
            text.append(f"{column}: " + ", ".join(f"{k} {v}" for k, v in tallies.items()))
    else:
        text.append("No retailer details (enrich=false).")
    text += [f"Warning: {w}" for w in result.get("warnings", [])]
    text.append("The workbook opens in Excel, Numbers or Google Sheets with IDs kept as text. To import the CSV into "
                "Google Sheets instead: File → Import → Upload, and turn off \"Convert text to numbers, dates, and "
                "formulas\" so IDs keep their leading zeros.")
    return text_result("\n".join(text), structured=result)


@_guard
def list_batches(args, ctx):
    settings = intake.album_settings()
    current = intake.current_album()
    rows = []
    for album_id, entry in settings.items():
        tally = intake.counts(album_id)
        rows.append({"batch": entry.get("batch"), "current": album_id == current,
                     "last_used": entry.get("last_used"), **tally})
    text = "\n".join(f"- {r['batch']}{' (current)' if r['current'] else ''}: {r['known']} photos, "
                     f"{r['processed']} done, {r['pending']} to do, {r['review']} need review"
                     for r in rows) or "No batches yet."
    return text_result(text, structured={"batches": rows, "inventory_folder": str(intake.data_dir())})


# --------------------------------------------------------------------------- schemas

_BATCH = {"type": "string", "description": "Batch name. Leave out to use the most recent album."}
_PHOTO = {
    "photo_id": {"type": "string", "description": "The photo's ID from list_pending (preferred)."},
    "position": {"type": "integer", "minimum": 1, "description": "The photo's position in the album list."},
}
_FIELDS = list(intake.ITEM_FIELDS)

TOOLS = [
    Tool("check_setup", "Check setup",
         "Check what's ready and what the volunteer should do next: browser setup stage (Browser Recipes from the "
         "Chrome Web Store, its connection, Google Photos access), inventory folder, retailer lookup. Call after each "
         "setup step and whenever something fails.",
         {"type": "object", "properties": {}}, check_setup, {"readOnlyHint": True}),
    Tool("connect_browser", "Connect Claude to Browser Recipes",
         "Set up the connection between this Claude extension and the Browser Recipes extension in Chrome (adds "
         "Chrome's connection file for the store-installed Browser Recipes only). Without confirm it only describes "
         "the change; call with confirm=true only after the volunteer agrees.",
         {"type": "object", "properties": {
             "confirm": {"type": "boolean", "description": "true only after the volunteer said yes to the plan."}}},
         connect_browser, {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}),
    Tool("sync_album", "Sync album",
         "Start here with the volunteer's album link, even before browser setup. Reads the shared album's photo "
         "list from the signed-in Chrome and adds new photos to the to-do list (metadata only, no pictures). If the "
         "browser side isn't ready, saves the link and returns the next setup step. Safe to repeat; earlier work is "
         "kept.",
         {"type": "object", "properties": {
             "album_link": {"type": "string", "description": "The shared album link exactly as the volunteer gave "
                                                             "it. Leave out to continue with the saved link."},
             "batch_name": {"type": "string", "description": "Short name for this donation batch, e.g. "
                                                             "'2026-11-29 donation'. Kept for later syncs."},
             "browser_tab_id": {"type": "integer", "description": "Browser Recipes tab ID, only if the volunteer "
                                                                  "names one."}}},
         sync_album, {"readOnlyHint": False, "openWorldHint": True}),
    Tool("list_pending", "List photos to do",
         "List photos that still need a decision, in album order, including ones that failed to load before.",
         {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100},
                                           "batch": _BATCH}},
         list_pending, {"readOnlyHint": True}),
    Tool("view_photo", "View a photo",
         "Get ONE photo from the signed-in browser and show it. The picture is downloaded once and reused (zooming "
         "does not download again). Use zoom to read small tag text. Photos already done are refused unless "
         "retry=true, which reopens the photo and downloads it again.",
         {"type": "object", "properties": {
             **_PHOTO,
             "zoom": {"description": "Part of the photo to enlarge: one of " + ", ".join(imaging.REGIONS)
                                     + ", or a box [left, top, right, bottom] with values 0–1.",
                      "anyOf": [{"type": "string"},
                                {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}]},
             "retry": {"type": "boolean", "description": "Reopen a done photo, or re-download a failed one."},
             "batch": _BATCH}},
         view_photo, {"readOnlyHint": False, "openWorldHint": True}),
    Tool("save_observation", "Save what a photo shows",
         "Save the decision and readings for one photo. This is what marks the photo done; save right after "
         "viewing it.",
         {"type": "object", "required": ["decision"], "properties": {
             **_PHOTO,
             "decision": {"type": "string", "enum": list(intake.DECISIONS),
                          "description": "item: shows a donated dress or its tags. no_inventory: nothing to "
                                         "record. needs_review: a person must decide."},
             "item_key": {"type": "string", "description": "Ties photos of the same dress together. Defaults to "
                                                           "the inventory number; reuse it for the dress's other "
                                                           "photos."},
             "role": {"type": "string", "enum": list(intake.ROLES)},
             "association": {"type": "string", "enum": list(intake.ASSOCIATIONS),
                             "description": "confirmed only if this photo shows the item's inventory number or tag."},
             "basis": {"type": "string", "description": "Why this photo belongs to the item."},
             **{f: {"type": "string", "description": d} for f, d in FIELD_DESCRIPTIONS.items()},
             "uncertain_fields": {"type": "array", "items": {"type": "string", "enum": _FIELDS}},
             "unreadable_fields": {"type": "array", "items": {"type": "string", "enum": _FIELDS}},
             "field_sources": {"type": "object", "additionalProperties": {"type": "string"},
                               "description": "Where each value came from, e.g. {\"style\": \"retail tag\", "
                                              "\"tag_qr_url\": \"machine-decoded QR\"}."},
             "other_observations": {"type": "object", "additionalProperties": {"type": "string"},
                                    "description": "Other printed tag details worth keeping."},
             "note": {"type": "string"},
             "corrected_by_volunteer": {"type": "boolean",
                                        "description": "The volunteer corrected this photo; their values win."},
             "batch": _BATCH}},
         save_observation, {"readOnlyHint": False, "idempotentHint": True}),
    Tool("review_batch", "Review the batch",
         "Summarize the batch: items with their photos, uncertain or conflicting readings, photos that need a "
         "person, photos that failed to load, and how many are still to do.",
         {"type": "object", "properties": {"batch": _BATCH}}, review_batch, {"readOnlyHint": True}),
    Tool("build_inventory_csv", "Build the inventory workbook",
         "Write the private inventory workbook (.xlsx) and CSV from everything saved so far (all sessions). The "
         "workbook's Inventory tab has one short row per dress (tag number, brand, style, tagged color, US size, "
         "Check / No flags with the reason, one photo link); its Metadata tab and the CSV keep every column, "
         "including photo links and public retailer details. Returns both paths (workbook first) and says whether "
         "any photos are still undecided. If it says 'working', call it again.",
         {"type": "object", "properties": {
             "enrich": {"type": "boolean", "description": "Add retailer details (default true)."},
             "wait_seconds": {"type": "number", "minimum": 0, "maximum": 55},
             "batch": _BATCH}},
         build_inventory_csv, {"readOnlyHint": False, "openWorldHint": True}),
    Tool("sheet_directions", "Google Sheets directions",
         "Get the volunteer's own, editable directions for putting inventory rows into the charity's Google Sheet "
         "(created from a starting template the first time), plus the latest inventory CSV and workbook paths.",
         {"type": "object", "properties": {}}, sheet_directions, {"readOnlyHint": False, "idempotentHint": True}),
    Tool("list_batches", "List batches", "List the donation albums worked on from this computer, with progress.",
         {"type": "object", "properties": {}}, list_batches, {"readOnlyHint": True}),
]


def _intake_prompt(arguments):
    link = (arguments.get("album_link") or "").strip()
    return ("Please catalog this donation album for Fairy Goodmothers and give me the inventory workbook.\n"
            f"Album link: {link or '(ask me for it)'}\n"
            "Start with the album link. If my browser isn't set up yet, walk me through it one step at a time, then "
            "continue with the same album. Go through the photos still to do one at a time (save each before the "
            "next), then review and build the inventory. Tell me the workbook path, how many photos are done or still "
            "to do, and which rows need checking.")


def _sheet_prompt(arguments):
    return ("Please put the latest donation inventory into our Google Sheet. Read my Google Sheets directions with "
            "sheet_directions and follow them; show me the proposed additions and conflicts before changing "
            "anything." + (f"\nSheet: {arguments['sheet']}" if (arguments.get("sheet") or "").strip() else ""))


PROMPTS = [
    Prompt("catalog_donation_album", "Catalog a donation album",
           "Turn a shared Google Photos donation album into the inventory workbook, setting up the browser first if "
           "needed and picking up where the last session stopped.",
           [{"name": "album_link", "description": "Shared album link", "required": True}],
           _intake_prompt),
    Prompt("update_google_sheet", "Update the inventory Google Sheet",
           "Put the latest inventory rows into the charity's Google Sheet, following the volunteer's own directions.",
           [{"name": "sheet", "description": "Sheet link or name (optional)", "required": False}],
           _sheet_prompt),
]
