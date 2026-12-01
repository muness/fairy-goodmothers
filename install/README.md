# Install the Fairy Goodmothers donation intake

> **Browser Recipes is in the Chrome Web Store** as an unlisted extension ([listing](https://chromewebstore.google.com/detail/lgddpblpdcbipdfbpnchigiiphakkohd)). Version 0.3.0 is published: it reads the whole album by scrolling it, downloads each photo in the extension's background, and, with its Google Docs and Google Drive recipes, downloads the charity's Excel file from Drive. Chrome updates an earlier install on its own.

A volunteer needs two normal installs, one in Claude and one in Chrome. Claude walks her through the Chrome one from the same chat. There's no Terminal, no files to edit, and nothing to load by hand.

For Claude, pick **one** file, depending on where she works:

| File | Use it in | What it is |
| --- | --- | --- |
| [`fairy-goodmothers-plugin-0.3.14.zip`](fairy-goodmothers-plugin-0.3.14.zip) | **Cowork** | The Claude plugin: the get-started, inventory and update-sheet skills, a `photo-reader` agent that reads each photo's tags on Sonnet, and the tools. A small start script finds or downloads uv (the version and checksums Claude Desktop pins), and uv runs the tools on its own Python |
| [`fairy-goodmothers-0.3.14.mcpb`](fairy-goodmothers-0.3.14.mcpb) | **Claude Desktop chats** | The Claude Desktop extension: the same tools. Claude runs them on its own uv and Python (server type `uv`) |
| [`SHA256SUMS`](SHA256SUMS) | | Checksums. Run `shasum -a 256 -c SHA256SUMS` here to check a download |

Both include the Browser Recipes connection program from [open-horizon-labs/browser-recipes @ `aef8dab`](https://github.com/open-horizon-labs/browser-recipes/commit/aef8daba1459ec9c83a402653ab2d19323f22034) (Apache-2.0). The project itself is Apache-2.0 ([LICENSE](../LICENSE)). To download a file, open it on GitHub and choose **Download raw file**.

Nobody installs Python. Install one: the plugin for Cowork, or the extension for Desktop chats. Cowork also loads Desktop extensions, so with both a Cowork task sees two copies of the tools. They share one inventory folder, so switching keeps the work done so far.

## What the volunteer does

You need a Mac or a Windows PC with Google Chrome and Claude Desktop, signed in to the Google account the donation albums are shared with.

1. **Install in Claude:**
   - **The plugin (Cowork), from the marketplace.** In the Claude desktop app, go to **Customize → Plugins → Add marketplace**, type `muness/fairy-goodmothers`, and install **fairy-goodmothers**. Turning on **Sync automatically** for that marketplace brings later fixes without another install. Then start a Cowork task and say "Help me get started with Fairy Goodmothers": the `get-started` skill walks her through setup as numbered steps.
   - **The plugin (Cowork), from the file.** Instead of the marketplace: **Customize → Plugins → Add → Upload plugin**, and choose `fairy-goodmothers-plugin-0.3.14.zip`. Run the inventory in a Cowork task on her own computer: the tools run there, outside Cowork's virtual machine, and that's how they reach Chrome. The first start downloads uv and a Python, so it needs an internet connection.
   - **Claude Desktop chats (extension).** Download `fairy-goodmothers-0.3.14.mcpb` from this folder on GitHub (open it, then **Download raw file**), double-click it, and click **Install** in Claude. Keep the suggested inventory folder (`Documents/Fairy Goodmothers`) or pick another.
2. **Start with the album link.** In Cowork, type `/fairy-goodmothers:inventory` followed by the album link, or just paste the link and ask Claude to catalog the album. In a Desktop chat, say:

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
3. **Photos.** In Cowork, the plugin's `photo-reader` agent views each photo and reads its tags on Sonnet, so the main conversation doesn't see each picture too. (On the first real album, Haiku hedged on or misread 9 of 33 sideways number tags; Sonnet read the same photos correctly.) The main conversation saves each reading before the next photo. In a Desktop chat there's no such agent: the model chosen for the chat reads every photo. If tags come back uncertain or unreadable, use Sonnet or a larger model for that album. Either way, doubtful readings get `Check` in the workbook.
4. **Open the workbook.** When the photos are done, Claude gives the path of the inventory workbook (`inventory/<batch>-inventory.xlsx` in the inventory folder). Its **Inventory** tab has one short row per dress, with `Check` on rows a person should look at. Its **Metadata** tab has every detail. A CSV with the same rows sits next to it.

Every permission is the usual kind she grants herself: Chrome's **Add to Chrome**, Browser Recipes' own switches and prompts, and Claude's tool approvals. Claude never changes Chrome's or Browser Recipes' settings.

## Cowork: what's verified and what isn't

From Anthropic's docs ([plugins](https://claude.com/docs/plugins/overview.md), [platform support](https://claude.com/docs/plugins/platform-support.md), [Cowork network access](https://claude.com/docs/cowork/guide/network-access.md)):

- **Upload:** **Customize → Plugins → Add → Upload plugin** takes a `.zip` (up to 200 MB) holding one `.claude-plugin/plugin.json`. The docs describe personal-plan users installing this way. They don't name Pro specifically.
- **Local server:** a plugin's local server loads in Cowork when the task runs on her computer, and runs outside the virtual machine. Regular Desktop chats ignore plugin servers and agents. That's why the `.mcpb` remains for chat users.
- **Settings:** Cowork doesn't prompt for plugin options, so the plugin uses the default inventory folder. To use a different folder, use the Desktop extension instead.
- **Not documented:** whether Cowork honors an agent's `model: sonnet` setting, and whether Chrome's native messaging works from a Cowork task. If the reader isn't available, the skill falls back to viewing photos in the main conversation.

Checked here, on Linux with the Claude Code CLI, not in the Cowork app:

- `claude plugin validate --strict` passes on the ZIP's contents.
- `claude -p --plugin-dir` loads the ZIP. It starts the server over stdio and runs the skill with a synthetic album and tag picture. The photo is fetched once, the `photo-reader` runs on its own model and reads the tag, and the main conversation saves the reading and builds the workbook.

An install through the Cowork app on a Mac or Windows PC hasn't been tested.

**Team or Enterprise:** an owner can turn off **User-created skills**, which removes **Upload plugin** from members' **Add** menu, or turn off **Skills**, which turns off plugins. An owner can instead publish the plugin in the organization's private marketplace ([admin docs](https://claude.com/docs/plugins/admin.md)). If the organization turns on the `requireCoworkFullVmSandbox` managed setting, plugin servers may run inside Cowork's virtual machine, and then they can't reach Chrome. Use the Desktop extension there.

## Windows: Claude installed as a packaged app

Claude for Windows is often installed as a packaged (MSIX) app. Windows then keeps everything Claude starts, including these tools, inside the package: their writes to AppData and to the registry go to a private copy that Chrome never sees. That's why the connection files live in `%USERPROFILE%\.fairy-goodmothers`, outside AppData, and why the Browser Recipes host and the tools' client both keep their shared key in `%USERPROFILE%\.fairy-goodmothers\bridge`.

The one thing a packaged Claude can't do is add the registry entry Chrome looks for. When the tools detect the package, `connect_browser` saves `Connect Browser Recipes to Claude.reg` in the connection folder, and Claude asks her to double-click it once. Windows asks her to confirm, then adds the entry outside the package. Without that, Browser Recipes shows "Command-line helper unavailable".

## Updating and removing

- **Claude extension:** double-click a newer `.mcpb`. **Cowork plugin:** upload the newer `.zip` the same way. Progress in the inventory folder is kept either way. (Since 0.3.1 there's an inventory workbook. Ask Claude to build the inventory again to get one for an album done earlier. That uses the saved readings and doesn't look at the photos again.) If the bundled connection program changed, Claude says the connection needs an update and asks for her OK again before replacing it.
- **Browser Recipes:** Chrome updates it from the store automatically.
- **Removing the connection:** delete `~/Library/Application Support/Google/Chrome/NativeMessagingHosts/org.openhorizonlabs.tab_recipes.json` and the folder `~/Library/Application Support/Fairy Goodmothers/browser-connection`. On Windows: delete the registry key `HKEY_CURRENT_USER\Software\Google\Chrome\NativeMessagingHosts\org.openhorizonlabs.tab_recipes` and the folders `%USERPROFILE%\.fairy-goodmothers\browser-connection` and `%USERPROFILE%\.fairy-goodmothers\bridge`. If Claude replaced an earlier Browser Recipes connection, a copy is in that folder's `backups/`.

## For maintainers

The Chrome Web Store identity comes from `desktop/store-identity.json`, which the publisher fills in:

| Field | Value |
| --- | --- |
| `status` | `pending`, then `in_review`, then `published`. The extension links to the store and sets up the connection only when this is `published`. Now: `published` (unlisted). |
| `chrome_web_store_id` | The 32-letter item ID the Chrome Web Store issued when the draft was created. It stays the same through review and publication. Never a temporary or unpacked ID. Now: `lgddpblpdcbipdfbpnchigiiphakkohd`. |
| `chrome_web_store_url` | `https://chromewebstore.google.com/detail/<ID>`. Unlisted items use the same detail URL. It works now. |
| `native_host_name` | `org.openhorizonlabs.tab_recipes`. It must match the extension's `connectNative` name. |

The connection allows exactly `chrome-extension://<ID>/`, never a wildcard. Before setting it up, Claude checks that Chrome itself installed that ID from the store into a profile, by looking for `Extensions/<ID>/<version>/` in that profile.

Then rebuild this folder and check it:

```sh
python3 desktop/build-mcpb --out install          # runs the official mcpb validate too
python3 plugin/build-plugin --out install         # runs claude plugin validate --strict too
cd install && shasum -a 256 fairy-goodmothers-*.mcpb fairy-goodmothers-plugin-*.zip > SHA256SUMS && cd ..
python3 -m unittest discover -s tests
```

`tests/test_install_dir.py` fails when:

- the committed `.mcpb` or plugin `.zip` differs from a fresh build
- the plugin `.zip` has a top-level `bin/` (Cowork refuses it), lacks its manifest at the root, or isn't Apache-2.0
- the checksum is wrong
- a browser extension ZIP or recipe JSON reappears here
- any file contains album or photo IDs, share keys, local paths or email addresses

`tests/test_browser_onboarding.py` covers every setup stage. It also runs the bundled connection program the way Chrome would, against a simulated extension.

**Still pending:** an end-to-end install on a real Mac and a Windows PC, in Claude Desktop and in Cowork, signed in to Google, with the store-published extension.
