---
name: update-sheet
description: Put the latest Fairy Goodmothers inventory rows into the charity's Google Sheet, following the volunteer's own directions. Use when a volunteer asks to update, sync, or add the donation inventory to the Google Sheet or "inventory system", or gives a docs.google.com spreadsheet link after an album is done.
argument-hint: "[Google Sheet link]"
---

# Update the inventory Google Sheet

The volunteer keeps the charity's inventory in a Google Sheet. The workbook and CSV on her computer are the source; the Sheet is where they go. Talk to her in plain words and change nothing in the Sheet until she approves the exact changes.

Sheet from the volunteer, if any: $ARGUMENTS

## 1. Read her directions

Call `sheet_directions`. It returns her own directions file (`Google Sheets directions.md` in her inventory folder) and creates it from a starting template the first time.

- If the "Decide before the first sync" items are still blank, ask her about each one in plain words: which Sheet and tab, whether dress numbers are ever reused (and whether a season or batch is part of the key), which inventory column goes under which Sheet header, which columns Claude may fill, and whether photo links belong in the Sheet. Write her answers into that file only if she says to, then follow them.
- Use the Sheet she names in chat or in her directions. Never guess or search for a different one.

## 2. Gather the rows

Read the latest `<batch>-inventory.csv` in the `inventory` folder of her inventory folder (`list_batches` shows the folder; `build_inventory_csv` gives the exact path). If no inventory has been built for this album yet, run the inventory skill first.

If the file can't be read from this chat, ask her to choose her inventory folder (usually `Documents/Fairy Goodmothers`) as the folder Claude works in, then try again. Don't ask her to paste the CSV.

Keep values as text: tag numbers, barcodes and retailer IDs keep their leading zeros and every digit.

## 3. Compare with the Sheet

Use Claude's Google Sheets or Google Drive connector to read the tab she named. If no Google connector is connected, tell her to connect Google Drive in Claude's settings, and stop.

Match rows by the key her directions name (by default, the tag number in the Inventory Number column). Sort every inventory row into one of these:

- **Add**: no matching row in the Sheet.
- **Fill**: a matching row has empty cells that her directions let Claude fill.
- **Conflict**: the matching row already has a different value, or more than one row matches. Never overwrite these. List them for her.
- **Hold**: the inventory row says `Check`, or a person still has to look at it (its `review_note` says so). Leave it out unless she says to include it.

Never change formulas, volunteer notes, existing values, or columns her directions don't name. Leave photo links out unless her directions say who should see them.

## 4. Show, then write

Show her the plan before writing anything: how many rows go in each group, then the Add and Fill rows by tag number with the values going in, then each Conflict and Hold with its reason. Don't show photo links unless she asks.

Write only after she says yes, and only what she approved. Afterwards, read the changed rows back and tell her what was added and filled, and what was left for her. If a write fails partway, say which rows went in. Running this again later is safe: rows already in the Sheet match and aren't added twice.

Don't call the inventory complete while photos are still to do or need review. Say how many photos are still to do or need a person.
