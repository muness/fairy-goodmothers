# Install the Fairy Goodmothers donation intake

> **The Chrome install link is pending.** Browser Recipes is submitted to the Chrome Web Store and is pending Google's review. The store has issued its item ID (`lgddpblpdcbipdfbpnchigiiphakkohd`, recorded in `desktop/store-identity.json` with status `in_review`). The listing isn't published yet: Google still has to approve it as an unlisted extension. Until then its store link doesn't work, and a new volunteer can't finish setup. Claude stops at "publisher pending" and doesn't show the link.
>
> When the listing is published, the publisher changes `status` to `published` in `desktop/store-identity.json`, rebuilds this folder, and removes this notice.

A volunteer needs two normal installs, one in Claude and one in Chrome. Claude walks her through the second one from the same chat. There's no Terminal, no files to edit, and nothing to load by hand.

| File | What it is |
| --- | --- |
| [`fairy-goodmothers-0.3.1.mcpb`](fairy-goodmothers-0.3.1.mcpb) | The Claude Desktop extension. It includes the Browser Recipes connection program from [open-horizon-labs/browser-recipes @ `aef8dab`](https://github.com/open-horizon-labs/browser-recipes/commit/aef8daba1459ec9c83a402653ab2d19323f22034) (Apache-2.0), so there's nothing to install from a terminal |
| [`SHA256SUMS`](SHA256SUMS) | Checksum. Run `shasum -a 256 -c SHA256SUMS` here to check the download |

These files live only in this private repository and aren't published anywhere else. To get the `.mcpb`, open it on GitHub and choose **Download raw file**.

## What the volunteer does

You need a Mac with Google Chrome and Claude Desktop, signed in to the Google account the donation albums are shared with.

1. **Install in Claude.** Double-click `fairy-goodmothers-0.3.1.mcpb`. Claude Desktop opens it. Click **Install**, and keep the suggested inventory folder (`Documents/Fairy Goodmothers`) or pick another. If macOS asks to install the "command line developer tools", click **Install**. They provide the Python the extension runs on.
2. **Start a chat with the album link.** In Claude Desktop, say:

   > Catalog this donation album: https://photos.google.com/share/…

   or pick **Catalog a donation album** from the **+** menu. Claude saves the link, then checks Chrome and tells her the one next thing to do:

   | Where she is | What Claude says |
   | --- | --- |
   | Browser Recipes not published in the Chrome Web Store yet | The publisher is still getting it approved. Nothing is wrong on her computer, and the album link is saved. Setup stops here until the listing exists. |
   | Chrome not installed | Install Chrome, sign in, then add Browser Recipes |
   | Browser Recipes not added yet | A Chrome Web Store link. She opens it in Chrome and clicks **Add to Chrome**, using the profile signed in to the album's Google account. |
   | Added, not connected to Claude | Claude explains exactly what connecting changes and asks for her OK. Then it adds one file Chrome reads, which lets only the store-installed Browser Recipes start the connection program. |
   | Connected, not switched on | In Browser Recipes' settings, turn on **Allow programs on this computer to run recipes** |
   | On, no Google Photos access yet | Open the album in Chrome, and click **Allow** when Browser Recipes asks for photos.google.com |
   | Ready | Claude continues with the same album link and goes through the photos still to do |

   After each step she tells Claude it's done. Claude checks again and gives the next step, or starts on the album.
3. **Open the workbook.** When the photos are done, Claude gives the path of the inventory workbook (`inventory/<batch>-inventory.xlsx` in the inventory folder). Its **Inventory** tab has one short row per dress, with `Check` on rows a person should look at. Its **Metadata** tab has every detail. A CSV with the same rows sits next to it.

Every permission is the usual kind she grants herself: Chrome's **Add to Chrome**, Browser Recipes' own switches and prompts, and Claude's tool approvals. Claude never changes Chrome's or Browser Recipes' settings.

## Why there's no second package for Claude

Claude also supports plugins (a skill plus a bundled server). Anthropic's documentation says a plugin's local server runs only in Cowork and Claude Code. Regular Claude Desktop chats ignore it, and the docs say nothing about whether a Cowork session can reach Chrome's native messaging. A plugin would therefore mean a second Claude-side install, and might not work at all. So the one `.mcpb` carries everything: the inventory workflow instructions, the **Catalog a donation album** and **Update the inventory Google Sheet** prompts, and the volunteer's editable Google Sheets directions. The `sheet_directions` tool creates those directions as `Google Sheets directions.md` in the inventory folder, and she can edit that file any time.

## Updating and removing

- **Claude extension:** double-click a newer `.mcpb`. Progress in the inventory folder is kept. (0.3.1 adds the inventory workbook. Ask Claude to build the inventory again to get one for an album done earlier. That uses the saved readings and doesn't look at the photos again.) If the bundled connection program changed, Claude says the connection needs an update and asks for her OK again before replacing it.
- **Browser Recipes:** Chrome updates it from the store automatically.
- **Removing the connection:** delete `~/Library/Application Support/Google/Chrome/NativeMessagingHosts/org.openhorizonlabs.tab_recipes.json` and the folder `~/Library/Application Support/Fairy Goodmothers/browser-connection`. If Claude replaced an earlier Browser Recipes connection file, a copy is in that folder's `backups/`.

## For maintainers

The Chrome Web Store identity comes from `desktop/store-identity.json`, which the publisher fills in:

| Field | Value |
| --- | --- |
| `status` | `pending`, then `in_review`, then `published`. The extension links to the store and sets up the connection only when this is `published`. Now: `in_review` (submitted, pending Google's review). |
| `chrome_web_store_id` | The 32-letter item ID the Chrome Web Store issued when the draft was created. It stays the same through review and publication. Never a temporary or unpacked ID. Now: `lgddpblpdcbipdfbpnchigiiphakkohd`. |
| `chrome_web_store_url` | `https://chromewebstore.google.com/detail/<ID>`. Unlisted items use the same detail URL. It opens only after publication. |
| `native_host_name` | `org.openhorizonlabs.tab_recipes`. It must match the extension's `connectNative` name. |

The connection allows exactly `chrome-extension://<ID>/`, never a wildcard. Before setting it up, Claude checks that Chrome itself installed that ID from the store into a profile, by looking for `Extensions/<ID>/<version>/` in that profile.

Then rebuild this folder and check it:

```sh
python3 desktop/build-mcpb --out install          # runs the official mcpb validate too
cd install && shasum -a 256 fairy-goodmothers-*.mcpb > SHA256SUMS && cd ..
python3 -m unittest discover -s tests
```

`tests/test_install_dir.py` fails when:

- the committed `.mcpb` differs from a fresh build
- the checksum is wrong
- a browser extension ZIP or recipe JSON reappears here
- any file contains album or photo IDs, share keys, local paths or email addresses

`tests/test_browser_onboarding.py` covers every setup stage. It also runs the bundled connection program the way Chrome would, against a simulated extension.

**Still pending:** an end-to-end install on a real Mac, signed in to Google, with the store-published extension. That waits until Google approves and publishes the listing.
