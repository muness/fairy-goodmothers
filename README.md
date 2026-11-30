# Fairy Goodmothers inventory tools

Fairy Goodmothers keeps photos of donated dresses in shared Google Photos albums. This folder turns one of those albums into an inventory workbook (Excel `.xlsx`) and CSV:

- **Claude Desktop extension** (`desktop/`). A volunteer gives Claude the album link. Claude looks at the photos one at a time, records what the dress tags say, and returns a private inventory workbook: a short Inventory tab, plus a Metadata tab with photo links and public retailer details. The same rows are also saved as a CSV. It saves progress after every photo, so work can stop and continue in a later chat.
- **Claude Cowork plugin** (`plugin/`). The same tools for Cowork, plus an `/fairy-goodmothers:inventory` skill, an `update-sheet` skill, and a `photo-reader` agent that reads each photo's tags on Sonnet. See [Claude Cowork plugin](#claude-cowork-plugin).
- **`album-links`**. A command-line tool that saves the album's photo links to a CSV. See [album-links](#album-links).
- **`inventory-workbook`**. A command-line tool that turns an inventory CSV into the same workbook. See [inventory-workbook](#inventory-workbook).

Both read the album through **Browser Recipes**, which runs in the volunteer's own signed-in browser. Many donation albums are shared with a Google account rather than by a public link. Google answers "not found" when anyone else asks for them, so the signed-in browser is the only way to see those photos.

## Claude Desktop extension

### What the volunteer needs (one time)

**Two normal installs: one in Claude, one in Chrome. Step-by-step guide: [install/README.md](install/README.md).** That guide includes the current store status: Browser Recipes is published in the Chrome Web Store as an unlisted extension.

1. **Claude Desktop on a Mac or Windows PC.** Double-click `install/fairy-goodmothers-<version>.mcpb` and click **Install**. Choose an inventory folder (default: `Documents/Fairy Goodmothers`). The extension's server type is `uv`: Claude provides the Python it runs on, so nothing else is installed. In Cowork, use the plugin instead (see [Claude Cowork plugin](#claude-cowork-plugin)).
2. **Start with the album link.** Claude saves it, then takes her through the browser side one step at a time:
   - add Browser Recipes from the Chrome Web Store;
   - with her OK, connect it to Claude (`connect_browser`);
   - switch on **Allow programs on this computer to run recipes**;
   - allow photos.google.com.

   Once everything is ready, Claude carries on with the same album.

The extension bundles the Browser Recipes connection program (its native messaging host and command-line client, `desktop/server/vendor/browser_recipes`, pinned to an upstream commit with hashes). That's why the volunteer needs no Terminal or pipx. The connection allows only the extension ID the Chrome Web Store issued, as recorded by the publisher in `desktop/store-identity.json`. The file holds the store-issued ID, and its status is `published`. If it ever isn't, setup stops with a clear "publisher pending" message and shows no store link.

To make the `.mcpb` file:

```sh
python3 desktop/build-mcpb                  # → dist/fairy-goodmothers-<version>.mcpb
python3 desktop/build-mcpb --out install    # refresh the committed installer (see install/README.md)
```

It bundles the server with `incremental_state.py`, `enrichment.py`, the vendored connection program, and `store-identity.json`. It's all standard-library Python, so nothing else gets installed. If `npx` is available, the build also runs the official `mcpb validate` on the manifest.

### Using it

Open the album in Chrome in grid view and scroll to the bottom so every photo has loaded. (On a first run, Claude handles browser setup first. See above.) Then, in Claude Desktop:

> Catalog this donation album: https://photos.google.com/share/…

Or pick **Catalog a donation album** from the **+** menu. Claude:

1. **Syncs the album** (`sync_album`). It asks the browser for the photo list: photo IDs, links, and taken times only. Nothing is downloaded. New photos join the to-do list, and photos already done stay done.
2. **Goes through the photos still to do** (`list_pending`, `view_photo`, `save_observation`). The browser fetches **one** photo at a time, at most 2048 px, through the volunteer's own session. Claude reads the tags, zooming in when needed, and saves its decision before it moves on:
   - `item`: a `both_tags` photo, showing the Fairy Goodmothers number tag and the maker's tag together. Claude saves the printed values (inventory number, style, tagged color, US size, retail ID, barcode text, QR link when readable). Only these photos go into the inventory.
   - `not_processable`: any other photo (`inventory_tag_only`, `maker_tag_only`, `dress_only` or `other`). It's saved with its type and a note, and listed for the volunteer with what it shows. Older saves called this `no_inventory`.
   - `needs_review`: a person must decide.

   A photo is marked done only once its decision is saved. A photo that fails to load stays on the to-do list with the error, and it's tried again later, never skipped.
3. **Builds the workbook and CSV** (`review_batch`, `build_inventory_csv`). Every row comes from everything saved so far, across chats, with the photo links and the retailer lookup from `enrichment.py`. Claude gives the workbook's path first, then the CSV's. It also says how many rows say Check and how many photos are done, still to do, or waiting for a person, and lists the photos that weren't processable.

To continue later, say "continue the donation album". Claude only looks at the photos still to do. A second pass over a finished album fetches nothing.

### Files

Everything stays in the inventory folder, readable only by the volunteer's account:

| File | What it holds |
| --- | --- |
| `intake.sqlite3` | Progress: every photo seen, its decision and readings, failures, history |
| `cache/<album>/` | The one copy of each photo Claude has looked at, so zooming or a later chat doesn't fetch it again |
| `inventory/<batch>-inventory.xlsx` | **The file to open.** Inventory tab (seven columns per dress) and Metadata tab (everything in the CSV) |
| `inventory/<batch>-inventory.csv` | The same rows as one CSV: tag readings, photo links, review notes, retailer details |
| `inventory/<batch>-observed.csv` | The same rows without retailer details (`-observed.xlsx` too when built with `enrich=false`) |

The first 12 CSV columns are `inventory_number, donation_batch, style, tagged_color, us_size, retail_id, code128_value, tag_photo_url, tag_photo_taken, overall_photo_url, tag_qr_url, review_note`. Then come `photo_links` (every photo of that dress), the photo positions and how they were linked, the uncertain fields, and the retailer columns. To import the CSV into Google Sheets, use File → Import → Upload, and turn off "Convert text to numbers, dates, and formulas" so IDs keep their leading zeros. The `update_google_sheet` workflow reads the CSV.

The workbook has two tabs with the same rows in the same order:

- **Inventory**: seven columns a volunteer can read at a glance: **Tag number, Brand, Style, Tagged color, US size, Check, Photo**. The header row stays put while scrolling, and every column has a filter.
  - **Check** says `Check` when a person should look at the row: a photo link isn't confirmed, a reading is unsure or unreadable, two photos disagree, the retailer page shows a different style or color or doesn't offer the size, or the volunteer's brand differs from the retailer's. Otherwise it says `No flags`. That only means nothing was marked doubtful. It doesn't mean anyone verified the row.
  - **Photo** links to the dress's tag photo, or its dress photo if no tag photo was saved. It reads `(not confirmed)` when the intake didn't confirm that this photo shows this dress.
  - **Brand** is the retailer's brand when the lookup found one, or else the brand the volunteer reported. How sure it is appears on the Metadata tab.
- **Metadata**: `Tag number`, then two summaries, `What to check` (the reasons behind Check) and `Brand from` (retailer page verified, retailer match likely, volunteer reported, or not found). Then come all the CSV's columns with their original names and values, including any columns the tools don't know about.

Every cell is stored as text, so tag numbers, barcodes and retailer IDs keep their leading zeros and long digits. The workbook opens in Excel, Numbers and Google Sheets (upload it to Drive).


To put rows into the charity's Google Sheet from the same chat, use the **Update the inventory Google Sheet** prompt. Claude reads the volunteer's own directions (`sheet_directions` creates `Google Sheets directions.md` in the inventory folder from a starting template, and she can edit it any time). It then uses Claude's Google Sheets connector, showing the proposed additions and conflicts before writing.

The charity's inventory is usually an Excel file in Drive, and it stays one. With the file open in Google Sheets in Chrome, `download_sheet_file` saves it, unconverted, to `sheet-downloads/` in the inventory folder through the Browser Recipes Google Docs recipe. `update_sheet_file` then plans the changes against a tab, the tag-number header and a column mapping:
- new dresses to add;
- empty cells to fill;
- conflicts, which are never written;
- rows marked Check, which are held back.

The plan writes nothing. After the volunteer approves it, the same call with `apply` and the plan's token saves an updated copy to `sheet-updates/`, plus a "not yet in the sheet" Markdown list of the held-back and conflicting dresses with their reasons. That copy changes only the one tab's XML and grows its ranges, and every other part of the file stays byte-identical. If two columns share a header, the mapping names the column letter, for example `Size (B)`. She uploads the copy with **Manage versions → Upload new version** on the same Drive file.

Photo links work like the album's share link, so Claude doesn't repeat them in chat unless asked.

### Limits

- **The photo list covers only photos the browser has loaded.** Google Photos loads thumbnails as you scroll, can unload ones far above, and the recipe returns at most 500 per read. Claude says how many photos it listed. It never calls a listing complete. Compare that count with the number the album shows. If the album shows more, scroll further and sync again: new photos are added, and nothing already done is lost. Photos missing from a later listing are kept.
- **A photo has to be loaded in the grid to be fetched.** If the browser says it isn't (`TARGET_UNAVAILABLE`), scroll to it and try again. The photo stays on the to-do list until then.
- **Zoom.** Shrinking and zooming photos uses the Mac's built-in `sips`, or ImageMagick or Pillow when installed. Windows has none of these built in. Without one, photos still show at normal size, but zoom doesn't work.
- Taken times come from the grid labels, which depend on the interface language. Recipes were tested on an English-language album.
- Claude reads tags from pictures, so readings can be wrong. Uncertain readings, conflicting readings from two photos of the same dress, and uncertain photo links all go into `review_note` for a person to check.

### Running from a checkout instead of the `.mcpb`

Add this to Claude Desktop's `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop. The data then goes to `private/` in this folder:

```json
{
  "mcpServers": {
    "fairy-goodmothers": {
      "command": "python3",
      "args": ["/path/to/fairy-goodmothers/desktop/server/fgm_server.py"]
    }
  }
}
```

Set `"env": {"FGM_DATA_DIR": "/some/folder"}` to use another folder. To use a separately installed `browser-recipes` command instead of the bundled one, set `BROWSER_RECIPES_BIN` to its path.

## Claude Cowork plugin

This repository is also a plugin marketplace (`.claude-plugin/marketplace.json`). In Cowork, **Customize → Plugins → Add marketplace** with `muness/fairy-goodmothers` installs the plugin from `plugins/fairy-goodmothers/`, the built plugin unpacked; Cowork reads the default branch. `install/fairy-goodmothers-plugin-<version>.zip` is the same plugin as one file: upload it in **Customize → Plugins → Add → Upload plugin**. The plugin carries its own server in `fairy-goodmothers.mcpb` (plugin.json `mcpServers`). Claude Code refuses an MCPB of server type `uv` inside a plugin ("Expected 'python' | 'node' | 'binary', received 'uv'"), so the bundle's type is `binary`, and its start command is a script: `server/start.sh` (macOS, Linux), or `server/start.ps1` through `platform_overrides` on Windows. The script uses uv from PATH, Claude Desktop's own copy, or a cached download of the version Claude Desktop pins (0.9.7, checksum-checked), then runs `uv run --no-project --python 3.12` with `UV_PYTHON_PREFERENCE=only-managed`, so it never picks a system or Microsoft Store Python. Install the plugin **or** the extension: Cowork also loads Desktop extensions. [install/README.md](install/README.md) explains what Anthropic documents about Cowork, and what's verified only in the Claude Code CLI.

- `skills/get-started`: the first-run guide. A short welcome, the both-tags photo habit, browser setup as "Step N of 5" from `check_setup`'s stage, then the first album.
- `skills/inventory`: the volunteer's step-by-step workflow, ending with the workbook path, then the CSV path.
- `agents/photo-reader.md` (`model: sonnet`, allowed only the plugin's `view_photo`): views one pending photo and returns a compact JSON observation. The main conversation saves it with `save_observation` before sending the next photo, so each photo is fetched once and the main conversation never sees the image. If the reader isn't available, the skill views photos directly.
- Photo types: every saved photo has a `photo_type`, and it decides the route. Only `both_tags` photos (the Fairy Goodmothers number tag and the maker's tag in one shot) go into the inventory. `inventory_tag_only`, `maker_tag_only`, `dress_only` and `other` photos are saved as not processable and listed for the volunteer by `review_batch` and `build_inventory_csv`, with what each shows. Earlier saves keep their old routing.
- `skills/update-sheet` (`context: fork`, `model: sonnet`): optional. It follows the volunteer's own `Google Sheets directions.md`. In Claude Code it runs as a forked helper on Sonnet that downloads her file and plans the update, then hands the plan and the exact write call back to the main conversation, which asks her and writes the copy. Cowork's support for `context: fork` and `model` isn't documented; if it runs the skill inline on her chosen model, the same steps still work, with Claude asking her directly.

```sh
python3 plugin/build-plugin                 # → dist/fairy-goodmothers-plugin-<version>.zip (runs claude plugin validate --strict)
python3 plugin/build-plugin --out install --tree plugins/fairy-goodmothers   # refresh the committed plugin and the marketplace copy
```

To try it with the Claude Code CLI: `claude --plugin-dir install/fairy-goodmothers-plugin-<version>.zip`.

## album-links

`album-links` saves the photos currently loaded in an album to `private/album-<album-id>.csv`. Each row has the photo's position, its link, and Google Photos' label. Rows stay in page order. It doesn't download images, pair photos, or assign dress IDs. It needs the same Browser Recipes setup as above.

```sh
./album-links --tab 123                  # a tab ID from `browser-recipes tabs`
./album-links --album 'https://photos.google.com/share/ALBUM_ID'
./album-links --tab 123 --append         # after scrolling further: add newly loaded photos
```

It prints a summary without links, such as `{ "tab": 123, "album": "ALBUM_ID", "file": "…", "rows": 48, "added": 48 }`. Add `--print` to include the rows. With `--tab` and `--album` together, it refuses a tab that shows a different album. A single read returns at most 500 photos. For a long album, read, scroll down, and read again with `--append`, scrolling from top to bottom only.

## inventory-workbook

`inventory-workbook` turns an inventory CSV into the workbook described above, next to the CSV. It only reads the CSV. Extra cells beyond the header row get their own `extra_column_<n>` columns, so nothing is dropped.

```sh
./inventory-workbook private/donation-inventory.csv       # → private/donation-inventory.xlsx
./inventory-workbook INVENTORY.csv --out OTHER.xlsx
```

It prints a summary without links, such as `{ "file": "…", "rows": 24, "rows_to_check": 5, "rows_without_flags": 19, "metadata_columns": 60 }`. It's standard-library Python 3.9+, like the extension.

## Optional retailer recipes

[`recipes/`](recipes/) holds read-only Browser Recipes for Adrianna Papell and Azazie product pages, packed into one importable [`recipes/catalog.json`](recipes/catalog.json). Album intake doesn't need them. See [recipes/README.md](recipes/README.md) to install and run them.

## Not part of the normal workflow: `neo_album.py`

`neo_album.py` downloads a whole album as a ZIP through BrowserOS neo ("Download all"). The extension doesn't use it, and the volunteer workflow doesn't need it: the extension fetches only the photos still to do, one at a time. Run it only when someone explicitly asks for a bulk copy. See its `--help`.

## Test

```sh
python3 -m unittest discover -s tests
```

Everything is synthetic. Nothing contacts a browser, Google Photos, or a retailer.

- `test_desktop_mcp.py` starts the extension's server as a subprocess and talks MCP over stdio, the way Claude Desktop does. `tests/fake-browser-recipes` stands in for the bridge, logs every call, and returns picture bytes like the real recipe. A fake `enrichment.py` stands in for the retailer lookup. The tests cover:
  - one fetch per photo
  - resuming in a new session
  - no fetches on a second pass, and exactly one on a forced retry
  - failed downloads staying on the to-do list
  - plain-language errors for each setup problem
  - the enrichment contract
  - private file modes
- `test_mcpb_bundle.py` builds the `.mcpb`, unpacks it, and runs the server from the bundle with the manifest's own command.
- `test_plugin_bundle.py` does the same for the Cowork plugin: it runs the command from `plugin.json` with `${CLAUDE_PLUGIN_ROOT}` and `${user_config.*}` filled in. It also checks the skills' and agent's frontmatter.
- `test_install_dir.py` checks that `install/` matches fresh builds of both packages, the checksums, and that the plugin ZIP has the layout Cowork accepts.
- `test_workbook.py` checks the workbook: its seven Inventory columns, Check reasons, `(not confirmed)` photo labels, Metadata values against the CSV cell for cell (all text), frozen headers, filters, links, and the `inventory-workbook` command. It reads the file with its own small reader (`tests/xlsx_support.py`), and also with openpyxl when that's installed.
- `test_desktop_units.py` covers link parsing, EXIF, image prep, label times, and how readings from several photos merge.
- `test_album_links.py`, `test_incremental_state.py`, `test_enrichment.py`, and `test_neo_album.py` test the other modules.
- `test_retailer_recipes.py` checks that `recipes/catalog.json` is current and that every retailer recipe only reads. With `BROWSER_RECIPES_RUNTIME` and `JSDOM_DIR` set, it also runs the recipes through Browser Recipes' validator and page code on synthetic pages. See [recipes/README.md](recipes/README.md).
