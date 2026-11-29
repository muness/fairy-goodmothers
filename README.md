# Fairy Goodmothers album links

Fairy Goodmothers keeps its dress inventory photos in shared Google Photos albums. `album-links` saves the photos currently loaded in one of those albums to a CSV on your computer. Each row has the photo's position on the page, its link, and the label Google Photos shows for it, usually a timestamp. Rows stay in page order.

The tool reads the album through the Browser Recipes extension already signed into your browser. It runs the community recipe **List the visible photos in a shared Google Photos album** (`google-photos/list-shared-album-photos`). It doesn't download images, pair front and back photos, assign dress IDs, or send data anywhere. Those decisions stay with a person.

## Before you start

1. Set up the Browser Recipes extension and its terminal bridge, and confirm `browser-recipes tabs` prints JSON. [Bridge setup](https://github.com/open-horizon-labs/browser-recipes/blob/main/bridge/README.md)
2. In Browser Recipes settings, turn on **Allow programs on this computer to run recipes**.
3. Install the Google Photos adapter and grant access to `https://photos.google.com`. If the community catalog doesn't list it yet, run `node scripts/pack.mjs > /tmp/catalog.json` in a catalog checkout that contains `adapters/google-photos`. Then choose that file under **Installed library** and click **Install changes**.
4. Open the shared album in grid view. Scroll until the photos you want have loaded.

Python 3.9 or later is enough. The tool has no other dependencies.

## Run it

Pass the album's tab ID, the album ID, or both. `browser-recipes tabs` lists tab IDs. Tabs the Google Photos adapter can read show `"adapterIds": ["google-photos"]`.

```sh
./album-links --tab 123
./album-links --album 'https://photos.google.com/share/ALBUM_ID?key=...'
./album-links --tab 123 --album ALBUM_ID
```

- **`--tab`** reads that tab.
- **`--album`** accepts the album ID or a pasted share link. The tool uses only the ID after `/share/`. Without `--tab`, it reads each Google Photos tab and uses the one whose photo links all belong to that album. A tab that isn't showing an album grid can add about four seconds. With `--tab`, it refuses to save a tab that shows a different album.

The CSV goes to `private/album-<album-id>.csv` unless you pass `--out`. The `private/` folder is created readable only by you, and git ignores it. The command prints a summary without links:

```json
{ "tab": 123, "album": "ALBUM_ID", "file": "private/album-ALBUM_ID.csv", "rows": 48, "added": 48 }
```

Add `--print` to include the rows in the output.

### Large albums

Google Photos loads thumbnails as you scroll and can drop ones that have scrolled out of view. A single read returns at most 500 photos. To cover a long album, read, scroll further down, then read again with `--append`:

```sh
./album-links --tab 123
# scroll down in the album
./album-links --tab 123 --append
```

`--append` keeps the rows already in the file and adds photos it hasn't seen, in the order they appear. Scroll in one direction only, from top to bottom, so the file follows the album order. Without `--append`, each run replaces the file.

## Run it from Claude Desktop

This repository doesn't add a Claude Desktop extension, connector, or MCP server. Instead, open a Claude Desktop session that can run commands in this folder, such as a Claude Code session, and ask it to run the tool:

> Run `browser-recipes tabs`, then run `./album-links --tab 123`. Tell me how many photos it saved and where the file is.

Claude reads `CLAUDE.md` here, which tells it to report only counts and the file path, keep the rows in order, and leave pairing and dress IDs to you. Photo links work like the album share link. Anyone with a link can open that photo. Ask for them in chat only when you need them.

## Optional: download a whole album through BrowserOS neo

Some albums are shared with your Google account rather than through a public link. Opened signed out, those links return "not found", so only a signed-in browser can get the photos. If you use [BrowserOS neo](https://browseros.com) and it is signed in to that account, `neo_album.py` gets the original photos the way you would by hand: it opens the album in a new background tab, clicks **More options**, then **Download all**. It checks the ZIP and copies it to `private/intake/`.

You need BrowserOS neo running and signed in, and nothing else. There's nothing to install, and you don't enter any passwords or keys.

```sh
export NEO_MCP_URL=http://127.0.0.1:9010/mcp    # BrowserOS neo's local MCP address
python3 neo_album.py --album 'https://photos.google.com/share/ALBUM_ID'
```

```json
{ "album": "ALBUM_ID", "file": "private/intake/album-ALBUM_ID-20261129T203000Z.zip", "bytes": 52000000,
  "entries": 17, "media": 17, "jpg": 17, "uncompressed_bytes": 51900000, "source": "browseros-neo",
  "browser_download": "/home/you/Downloads/Album.zip", "closed_tab": 61 }
```

`9010` is BrowserOS neo's usual address. If a second BrowserOS is running, for example a headless copy another program started, that copy can take `9010`, and your signed-in neo moves to the next free port (`9012` on the machine this was tested on). The wrong copy shows up as "lost its browser window" or a sign-in error. Use the address your signed-in BrowserOS neo gives for connecting apps.

Tested live on 2026-11-29 with an album shared with the signed-in account. Opened signed out, that album returns 404. Through neo, the run took 17 seconds and staged a fresh ZIP with all 17 photos, including one Motion Photo (`.MP.jpg`). The album showed 17 photos, and the ZIP held the same 17 file names as a manual Download all.

- Compare `entries` with the photo count the album shows. If they differ, say so before you use the ZIP.
- Entries in the ZIP aren't in album order, and their modified times are the export time. Use each photo's capture time (EXIF, or the `PXL_YYYYMMDD_HHMMSS` name, which is UTC) for order.
- The tool talks only to a BrowserOS neo on this computer (`127.0.0.1` or `localhost`). It works in its own tab and leaves your tabs and other agents' tabs alone. It closes its tab when it finishes. If something goes wrong, for example Google asks you to sign in, it leaves the tab open so you can fix it there.
- It doesn't change album sharing, extract the ZIP, or delete the copy in your Downloads folder.

### Without the script: ask Claude Desktop

If Claude Desktop has the BrowserOS neo connector, you can skip `NEO_MCP_URL` and ask:

> Using BrowserOS neo, open this album in a new tab: `<album link>`. Click More options, then Download all, and tell me the path of the downloaded ZIP. Then run `python3 neo_album.py --album '<album link>' --zip '<that path>'` here and tell me the entries count and the file path.

`--zip` skips the browser. It checks a ZIP you already have and copies it into `private/intake/` the same way.

## Test

```sh
python3 -m unittest discover -s tests
```

The tests run `album-links` against `tests/fake-browser-recipes`, a stand-in for the bridge that replays the synthetic albums in `tests/fixtures/`. They check page order, duplicate removal, appending after a scroll, album matching, file permissions, and that stdout contains no links. They don't contact a browser or Google Photos. `tests/test_neo_album.py` runs `neo_album.py` against a synthetic local MCP server and synthetic ZIPs.

## Limits

- The tool reads only the photos Google Photos has loaded on the page, up to 500 per run.
- It reads the grid's link labels, which depend on the interface language. The recipe was tested on an English-language album.
- If Google Photos changes its page, the catalog adapter's `album-photo-links` selector needs an update. This repository doesn't change the recipe or the Browser Recipes runtime.
