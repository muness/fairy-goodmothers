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

## Test

```sh
python3 -m unittest discover -s tests
```

The tests run `album-links` against `tests/fake-browser-recipes`, a stand-in for the bridge that replays the synthetic albums in `tests/fixtures/`. They check page order, duplicate removal, appending after a scroll, album matching, file permissions, and that stdout contains no links. They don't contact a browser or Google Photos.

## Limits

- The tool reads only the photos Google Photos has loaded on the page, up to 500 per run.
- It reads the grid's link labels, which depend on the interface language. The recipe was tested on an English-language album.
- If Google Photos changes its page, the catalog adapter's `album-photo-links` selector needs an update. This repository doesn't change the recipe or the Browser Recipes runtime.
