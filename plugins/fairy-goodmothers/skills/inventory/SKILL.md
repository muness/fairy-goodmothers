---
name: inventory
description: Turn a shared Google Photos donation album into the Fairy Goodmothers inventory workbook, or continue one already started. Use when a volunteer gives a photos.google.com album link, asks to catalog or inventory donated dresses, or says to continue the donation album.
argument-hint: "[shared album link]"
---

# Fairy Goodmothers inventory

Talk the volunteer through this in plain words, one step at a time. The Fairy Goodmothers tools (from the Fairy Goodmothers Desktop extension) do the work and save progress after every photo. The server's own instructions also apply.

Album link from the volunteer, if any: $ARGUMENTS

## 1. Start with the album

- Given a link: call `sync_album` with it. Use only the link she gives you; never guess one.
- No link: call `list_batches`. If an album is in progress, offer to continue it. Otherwise ask her for the shared album link.

If `sync_album` returns a setup step instead of a photo list, walk her through that one step and call `check_setup` when she says it's done. `connect_browser` changes files on her computer: call it without `confirm` first, explain what it shows, and use `confirm=true` only after she says yes. Never change Chrome's or Browser Recipes' settings for her. If setup says the publisher is pending, say so plainly and stop: the Chrome Web Store listing isn't published yet, nothing is wrong on her computer, and her album link is saved.

When setup is ready, call `sync_album` again. Tell her how many photos were listed, and that the list covers only the photos the browser has loaded. If the album shows more, she can scroll further in Chrome and you sync again.

## 2. Read the photos still to do

Call `list_pending`. Then take the pending photos in order, one at a time:

1. Send the `photo-reader` agent the photo's position (and the batch name if more than one album is in progress). It views that photo itself, on a smaller model, and returns one JSON observation. Don't call `view_photo` for that photo yourself, so the picture is fetched and read only once.
2. Save its observation with `save_observation` right away, before sending the next photo:
   - Copy `photo_type`, `decision`, the printed values, `role`, `uncertain_fields`, `unreadable_fields`, `field_sources`, `other_observations` and `note` as returned. Never add or "fix" a value the reader didn't report.
   - The photo type decides the route. A `both_tags` photo (the Fairy Goodmothers number tag and the maker's tag together) goes into the inventory as an `item`; its `item_key` is the inventory number. Every other photo (one tag only, a dress or rack, anything else) is `not_processable`: it's saved with its type and note, and nothing from it goes into the inventory. Don't link it to a dress.
3. If the reader reports a `load_error`, save nothing. The photo stays on the to-do list. Move on and try it again at the end: Browser Recipes scrolls the album to a photo by itself, so a second try often works. The error ends with Browser Recipes' own reason in parentheses; keep it in mind for the next step.

If a photo fails again, or several photos in a row fail with `IMAGE_UNAVAILABLE` or `TARGET_UNAVAILABLE` (for example "the photo tile has no picture yet"), Chrome probably isn't drawing the album page: it pauses a page whose window is minimized or covered, and pictures then never load. Before asking her, use what this task has, in this order:

- **If you can control Chrome** (Claude in Chrome tools are connected): use them only on the album tab. Bring it to the front, close a full-size photo if one is open, and scroll the grid to the photo (photo N of M, counting from the top). Then try the photo again. Don't read or save photos through those tools: photos are read only through `view_photo`.
- **If you can see the screen** (computer use is on; it can look at Chrome but not click or scroll in it): take one look at what Chrome shows, then tell her the single thing to change, such as "the album window is behind Claude", "a photo is open full-size", or "Google is asking you to sign in".
- **Otherwise ask her:** put the Chrome window with the album next to Claude so both are visible (not minimized or behind Claude), close any photo that's open full-size, and scroll slowly to photo N. Tell her to say "done", then try the photo again.

Never ask her to turn on computer use or Claude in Chrome just for this. Asking her to put the album window in view is simpler.

Send one photo per reader, and wait for its answer before sending the next, so every photo is saved before another is viewed. Don't send a photo again once its observation is saved. If the `photo-reader` agent isn't available in this app, or it answers that it has no `view_photo` tool, stop using it for this session: view each photo yourself with `view_photo` and save it before the next one.

Keep chat short: after every 10 photos or so, give her the counts done and still to do, and how many weren't processable. Refer to photos by position. Don't quote photo links, album IDs, or file contents unless she asks.

## 3. Build the workbook

Call `review_batch`, then `build_inventory_csv` (call it again while it says "working"). Tell her:

1. **The workbook path first.** Its Inventory tab has one short row per dress. `Check` marks a row a person should look at, and the reasons are in the Metadata tab's `What to check` column. `No flags` only means nothing was marked doubtful; it isn't a verification.
2. Then the CSV path (same rows, every column).
3. How many rows there are and how many say Check, how many photos are done, still to do, or need a person, and that the listing covers only the photos the browser had loaded.
4. The photos that weren't processable, by position, with what each shows (and the tag number if one was visible). Only photos with both tags go into the inventory, so this is expected, not an error. If a dress she cares about is only in a one-tag photo, she can retake it with both tags in the shot.

Never call the inventory complete while photos are still to do or need review.

## Optional: the charity's Google Sheet

Only if she asks: use the `/fairy-goodmothers:update-sheet` skill. It follows her own editable directions (`Google Sheets directions.md` in her inventory folder, from `sheet_directions`) and shows the proposed additions and conflicts before changing anything. The workbook on her computer stays the source.
