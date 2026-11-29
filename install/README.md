# Install the Fairy Goodmothers donation intake

Everything a volunteer's Mac needs, pinned to versions tested together. These files live only in this private repository and aren't published anywhere else. Download them from GitHub: open each file and choose **Download raw file**, or clone the repository.

| File | What it is |
| --- | --- |
| [`fairy-goodmothers-0.2.0.mcpb`](fairy-goodmothers-0.2.0.mcpb) | The Claude Desktop extension, built from `desktop/` in this repository |
| [`browser-recipes-chromium-aef8dab.zip`](browser-recipes-chromium-aef8dab.zip) | The Browser Recipes browser extension, built from [open-horizon-labs/browser-recipes @ `aef8dab`](https://github.com/open-horizon-labs/browser-recipes/commit/aef8daba1459ec9c83a402653ab2d19323f22034) |
| [`google-photos-recipes-aef8dab.json`](google-photos-recipes-aef8dab.json) | The reviewed Google Photos recipes: *list-shared-album-photos* and *fetch-shared-album-photo* |
| [`SHA256SUMS`](SHA256SUMS) | Checksums. Run `shasum -a 256 -c SHA256SUMS` in this folder to check the downloads |

**Why the browser extension is here.** The *fetch-shared-album-photo* recipe needs the extension's `readImage` step, which exists only from commit `aef8dab` on upstream's `fetch-shared-album-photo` branch. Upstream CI builds that branch but publishes the extension download only from `main` and version tags, so there is no official download of this build yet. This ZIP is the exact build used in the tests and live runs: it matches that commit's `dist/` byte for byte. Its manifest still says version `0.1.0`, the same as older builds, so go by the commit in the file name. Use a release from upstream only once it says it includes `readImage` / *fetch-shared-album-photo*. Older builds reject the recipe file.

## Setup on the volunteer's Mac (one time, about 15 minutes)

You need Google Chrome (or Chromium), Claude Desktop, and an internet connection. If macOS asks to install the "command line developer tools" at any point, click **Install**. They provide `python3`.

### 1. Browser extension

1. Unzip `browser-recipes-chromium-aef8dab.zip` into a folder that will stay put, for example `~/Applications/Browser Recipes`. Chrome loads the extension from that folder every time it starts.
2. In Chrome, open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, and choose that folder.
3. Copy the extension's **ID**, a 32-letter code shown on its card. You need it in step 2.

### 2. Native host (the terminal bridge)

The Claude Desktop extension talks to the browser through the `browser-recipes` program. Install it from the same upstream commit, then register it with Chrome:

```sh
python3 -m pip install --user pipx && python3 -m pipx ensurepath      # once; or: brew install pipx
pipx install "git+https://github.com/open-horizon-labs/browser-recipes.git@aef8daba1459ec9c83a402653ab2d19323f22034#subdirectory=bridge"
browser-recipes install YOUR_EXTENSION_ID                              # add --browser chromium for Chromium
```

Open a new Terminal window after `ensurepath` so `browser-recipes` is found. `browser-recipes install` writes Chrome's native messaging manifest and prints its path. To remove the bridge later, delete that file. [Upstream bridge guide](https://github.com/open-horizon-labs/browser-recipes/blob/aef8daba1459ec9c83a402653ab2d19323f22034/bridge/README.md)

### 3. Google Photos recipes

1. Open the Browser Recipes extension's **Settings**.
2. Turn on **Allow programs on this computer to run recipes**.
3. Under **Installed library**, choose `google-photos-recipes-aef8dab.json` and click **Install changes**. If it asks to update the `google-photos` adapter, accept.
4. When Chrome asks for access to `photos.google.com`, allow it. Keep **Read documents and attachments** on for photos.google.com. It's on by default, and the photo fetch needs it.
5. Check in Terminal: `browser-recipes catalog` should list both `list-shared-album-photos` and `fetch-shared-album-photo`.

### 4. Claude Desktop extension

1. Double-click `fairy-goodmothers-0.2.0.mcpb`. Claude Desktop opens it. Click **Install**.
2. Choose the **Inventory folder**. The default is `Documents/Fairy Goodmothers`. Progress, the photos Claude looked at, and the CSVs are kept there, readable only by this Mac account.
3. Leave **Browser Recipes program** empty unless the next step says it can't be found. pipx puts it in `~/.local/bin/browser-recipes`.

### 5. Check

In Chrome, open any shared donation album in grid view. In a new Claude Desktop chat, say **"check setup"**. Claude answers **Ready**, or names exactly what's missing: the adapter isn't granted, the recipe isn't installed, no album tab is open, or the folder can't be written.

Then: *"Catalog this donation album: https://photos.google.com/share/…"*. See [the main README](../README.md#claude-desktop-extension) for how it works and its limits. Most importantly, it can only list the photos the browser has loaded, so scroll the album to the bottom first.

## Updating

- **Claude Desktop extension:** double-click a newer `.mcpb`. The inventory folder and its progress are kept.
- **Browser extension:** unzip the new build over the same folder and click the reload icon on its card in `chrome://extensions`. The ID stays the same as long as the folder does. If the folder changes, run `browser-recipes install NEW_ID` again.
- **Recipes:** install the new JSON the same way as in step 3.

## For maintainers: refreshing this folder

```sh
python3 desktop/build-mcpb --out install          # rebuild the .mcpb (runs the official mcpb validate)
cd install && shasum -a 256 fairy-goodmothers-*.mcpb browser-recipes-chromium-*.zip google-photos-recipes-*.json > SHA256SUMS
python3 -m unittest discover -s tests -p "test_install_dir.py"
```

`tests/test_install_dir.py` fails when:

- the committed `.mcpb` no longer matches a fresh build of the current sources
- a checksum is wrong
- the recipe file contains anything beyond the Google Photos adapter and its two read-only recipes
- any file in this folder contains album or photo IDs, share keys, local paths, or email addresses

Delete old versions when you add new ones, so a volunteer can't pick the wrong file.
