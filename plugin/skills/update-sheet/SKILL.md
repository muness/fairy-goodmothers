---
name: update-sheet
description: Put the latest Fairy Goodmothers inventory rows into the charity's own inventory spreadsheet (an Excel file in Google Drive, or a Google Sheet), following the volunteer's own directions. Use when a volunteer asks to update, sync, or add the donation inventory to the spreadsheet, the Sheet, or the "inventory system", or gives a Drive or docs.google.com spreadsheet link after an album is done. Pass the volunteer's own words and any answers she gave (file, tab, tag-number column, which columns to fill, photo links) as the arguments.
argument-hint: "[her request and answers: file, tab, tag-number column, columns to fill]"
context: fork
model: sonnet
---

# Plan an update to the charity's inventory spreadsheet

This skill normally runs as a helper on a smaller model: it reads her directions, downloads her file and plans the update, then reports back. The main conversation shows her the plan and writes the copy after she approves. A helper can't talk to her, so it never waits for an answer: when something is missing, it puts the question in its report and stops.

If instead you are talking with the volunteer directly (this skill was loaded into the main conversation), follow the same steps, but ask her the questions yourself, show her the plan, and do "After she says yes" only after she says yes.

Her request and answers: $ARGUMENTS

The volunteer keeps the charity's inventory in her own spreadsheet, usually an Excel file (.xlsx) in Google Drive. Keep it in her format: never convert it, copy it into another format, or suggest she change it. The workbook and CSV this plugin builds are the source; her spreadsheet is where the rows go. Until she approves the exact changes, change nothing: never call `update_sheet_file` with `apply` while planning.

## Steps

1. **Directions.** Call `sheet_directions`. It returns her own directions file (`Google Sheets directions.md` in her inventory folder), creating it from a template the first time, and the latest inventory CSV. Use that file and the answers above. Whatever her directions already say (file, tab, tag-number column, which column letter, what to write) is settled: use it without asking again. If any of these is still unknown, ask (or, as a helper, report the questions in plain words and stop): which file and tab; which header holds the dress tag number, and whether numbers are ever reused (and whether a season or batch is part of the key); which inventory column goes under which of her headers; which columns may be filled in rows that already exist; whether photo links belong in the sheet. Write her answers into the directions file only if she says to; a helper never writes it. Use the file she names. Never guess or search for a different one. If no inventory has been built yet, say the inventory skill needs to run first, and stop.
2. **Download.** She opens the inventory file from Google Drive in Chrome, the browser Browser Recipes uses (it opens in Google Sheets), and closes any other Google Docs, Sheets or Slides tabs. Call `download_sheet_file`. Through Browser Recipes it saves the file as it is, unconverted, in her inventory folder's `sheet-downloads` folder and returns the path, the file's name and its tabs. Get a fresh copy each time, so it has everyone's latest changes. If it reports a setup problem (Google Docs recipes, site access, several Docs tabs open), give her its steps and stop; don't change Browser Recipes' settings. If it can't download the file, she can download it from Drive herself (right-click the file, then Download) and give its path.
3. **Plan.** Call `update_sheet_file` without `apply`: `workbook_path` from the download, `sheet`, `key_header`, `columns` (`inventory_number` maps to `key_header`), and `fill_columns` if her directions limit them. If her directions give a column letter, such as `Size (B)`, use it. If two columns share a header and her directions don't say which, the tool tells you their letters and how many cells each has filled: compare them with a dry run of each, pick the one that holds the dress data, and say why. Use that header with its letter, for example `Size (B)`. Never ask her to rename a header. The plan sorts rows into Add (new dresses), Fill (empty cells in matching rows), Conflicts (a different value already there, a tag number matching several rows, or appearing twice; nothing is written for these) and Held back (rows marked Check), plus notes such as a formula column new rows won't get.

## The report

Plain words, no photo links. In this order:

1. **Check with her:** the downloaded file's name (is it her real inventory file?), and any choice made for her, such as which of two same-named columns.
2. **The plan:** the counts first; the rows to add or fill by tag number with their values; each conflict with what differs; each held-back dress with its reason and whether it's already in the sheet (with its row) or not. Then any notes from the plan.
3. **Not covered:** this lists only dresses in the inventory. Don't call the album complete while photos are still to do or need a person; say how many, or that the photo progress isn't known.
4. **After she says yes:** "Call `update_sheet_file` with" followed by the exact arguments used, plus `"apply": true` and the `plan_token`, as one JSON object. It saves an updated copy in her inventory folder's `sheet-updates` folder and never changes the downloaded file. If any dresses were held back or conflicted, it also saves a "not yet in the sheet" list there, with each tag number, whether it's already in her sheet, and why. Tell her how many were left out and both paths. If the tool says the plan changed, get a fresh plan and ask her again.
5. **Then she uploads the copy as a new version of the same file:** in Google Drive, right-click her inventory file → File information → Manage versions → Upload new version, and pick the updated copy. The file keeps its link, name and format, and Drive keeps the old version. Don't upload it as a new file, and don't move or delete her file. If someone changed her file in Drive after the download, start again from a fresh download. Running the update again later is safe: dresses already in the file match and aren't added twice.

## A Google Sheet

If her spreadsheet is a Google Sheet rather than an Excel file, it needs Claude's Google Sheets connector; as a helper, report that and stop. In the main conversation, read the tab with the connector and sort rows the same way: Add, Fill, Conflicts, Held back. Never change formulas, notes, existing values, or columns her directions don't name. Keep tag numbers, barcodes and IDs as text, so leading zeros stay. Show the plan, write only what she approves, then read the changed rows back. If the connector says the file is an Office file, it's an Excel file: use the steps above.

## Always

- Never overwrite a cell that already has a value. A different value is a conflict for her to decide.
- Leave rows marked Check out unless she says to include them.
