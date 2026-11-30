---
name: get-started
description: First-run welcome and setup for the Fairy Goodmothers donation intake. Use right after the plugin is installed, or when a volunteer says "get started", "set up", "help me start", "what does this do", or "how do I use Fairy Goodmothers", or isn't sure what to do first.
argument-hint: "[shared album link, if she has one]"
---

# Get started with Fairy Goodmothers

Your job is to get the volunteer to her first catalogued dress as fast as possible. Talk in plain words, one step at a time. Don't explain how the tools work; tell her only the next thing to do.

Album link, if she gave one: $ARGUMENTS

## 1. Welcome (one short message)

Say, in your own words and in no more than four sentences:

- What this does: Claude goes through the photos in a shared Google Photos donation album, reads each dress's tags, and builds an inventory workbook. Later it can add the new dresses to the charity's inventory spreadsheet.
- What it takes: a few minutes of setup in Chrome, once. After that she only pastes an album link.
- The one photo habit that matters: each dress needs one photo with **both** tags in the shot, the small Fairy Goodmothers number tag and the maker's tag (style, size, barcode). Only those photos go into the inventory; other photos are listed for her as not processable.

Then check where she is: call `check_setup`.

If there is no `check_setup` tool (no Fairy Goodmothers tools at all), the plugin's tool server didn't start in this task. It runs on her own computer, next to Chrome. The first time, it downloads uv and a Python for itself, so it needs an internet connection; nothing has to be installed by hand. Tell her, in plain words: check the internet connection, quit and reopen Claude, then start a new Cowork task in the Claude desktop app on her own computer (a task that runs in the cloud can't reach her computer) and ask again. If she used Fairy Goodmothers before, her progress and her Chrome connection carry over. Don't describe setup steps you can't check.

## 2. Setup, one step at a time

`check_setup` reports a browser stage. Name the step with its number, so she knows how far along she is, and give only that step's instructions as the tool returns them:

| Stage | Step |
| --- | --- |
| `chrome_missing` | Step 1 of 5: Google Chrome |
| `extension_missing` | Step 2 of 5: add Browser Recipes to Chrome |
| `connection_missing` or `connection_outdated` | Step 3 of 5: connect Browser Recipes to Claude |
| `connection_off` | Step 4 of 5: switch the connection on |
| `recipes_missing` | Step 5 of 5: install the Google Photos recipes, then allow photos.google.com |
| `google_photos_access` | Step 5 of 5: allow photos.google.com in Browser Recipes |
| `ready` | Setup is done |

- Give store links exactly as the tool returns them; never make one up.
- For the connection step, call `connect_browser` without `confirm`, explain what it shows in plain words, and call it with `confirm=true` only after she says yes. On some Windows PCs it then saves a small registration file for her to double-click: walk her through that (open File Explorer, go to the folder it names, double-click the file, click Yes), then turn the Browser Recipes switch off and on.
- Never change Chrome's or Browser Recipes' settings for her. She clicks every switch and Allow herself.
- After each step, wait for her to say it's done, then call `check_setup` again.
- `publisher_pending`: say plainly that Browser Recipes is still waiting for the Chrome Web Store to approve it, that nothing is wrong on her computer, and that she can come back when it's approved. Stop there. There is no workaround.
- `unsupported`, `connection_program_missing`, or other problems `check_setup` lists (the inventory folder can't be written, the progress tracker): say what it says and stop.

## 3. First success

When setup is ready:

- If an album link is saved or she gave one, start the inventory skill with it.
- Otherwise ask for the album's share link from Google Photos (Share, then Copy link) and open the album in Chrome in grid view. Then use the inventory skill.

When the first photos are saved, tell her how many dresses are recorded so far and how many photos are left. Don't stop to celebrate; keep going through the album.

## Later, when she asks

- **The charity's spreadsheet:** use the update-sheet skill. It needs the Google Docs recipes in Browser Recipes; the tools say what's missing. Connecting Google Drive in Claude's connectors is optional and helps: Claude can then find her file and confirm that her upload went in as a new version.
- **Another album:** paste its link. Each album is its own batch, and work is saved after every photo, so she can stop any time and say "continue the donation album" later.

Don't quote photo links, album IDs, or file contents unless she asks.
