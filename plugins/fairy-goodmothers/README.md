# Fairy Goodmothers Donation Intake (Claude plugin)

This plugin turns a shared Google Photos album of donated dresses into a private inventory workbook (Excel) and CSV. It can then put the rows into the charity's Google Sheet. It is for **Claude Cowork** (and Claude Code). Regular Claude Desktop chats don't run a plugin's tools. Use the `.mcpb` Desktop extension there instead, and don't install both on one computer.

## Install in Cowork

1. In the Claude desktop app, open **Customize**, then **Plugins**.
2. Choose **Add marketplace** and type `muness/fairy-goodmothers`.
3. Install **fairy-goodmothers**. To get fixes without doing anything, turn on **Sync automatically** for that marketplace.
4. Start a Cowork task on this computer and say "Help me get started with Fairy Goodmothers". Claude takes it from there, one step at a time.

In Claude Code: `/plugin install fairy-goodmothers --marketplace muness/fairy-goodmothers`

## What's inside

| Part | What it does |
| --- | --- |
| **get-started** skill | The first-run guide: what the plugin does, the one photo habit that matters (both tags in one shot), and browser setup as numbered steps, ending with your first album. |
| **inventory** skill | Paste an album link (or say "continue the donation album"). Claude goes through the photos still to do one at a time, records what the dress tags say, and builds the workbook. |
| **update-sheet** skill | Puts the latest inventory rows into the charity's own spreadsheet, following your own directions. For the Excel file in Drive, Claude adds new dresses and fills empty cells in a copy, never changes a cell that has a value, and shows every addition and conflict before writing. You then upload the copy as a new version of the same Drive file. |
| **photo-reader** agent | Views one photo and reads its tags, so the main conversation doesn't see each picture too. It's set to run on Sonnet, which reads the sideways and upside-down number tags that Haiku misread. Claude Code honors that setting. Cowork's docs don't say whether it does. |
| Tools | The Fairy Goodmothers tools, in `fairy-goodmothers.mcpb`. A start script (sh on a Mac, PowerShell on Windows) finds or downloads uv, the same version and checksums Claude Desktop uses, and uv runs the tools on its own Python. Nothing to install by hand. |

## What you need

- A Mac or Windows PC with Google Chrome, signed in to the Google account the donation albums are shared with.
- An internet connection the first time, when the tools download uv and a Python for themselves.
- **Browser Recipes** from the Chrome Web Store. Claude walks you through adding and connecting it the first time. It's an unlisted Chrome Web Store extension; Claude gives you the link.
- For the spreadsheet: open the Excel file from Drive in Chrome (it opens in Google Sheets) and Claude downloads it, unconverted, through Browser Recipes. This needs the Google Docs recipes and their site access; Claude tells you if they're missing. Afterwards, right-click that same file in Drive and choose **File information → Manage versions → Upload new version** to put the updated copy in. The file keeps its link, its name and its format. Uploading it into the folder instead makes a second file and leaves the original unchanged. (A Google Sheet works through Claude's Google Sheets connector instead.)
- Only for a Google Sheet (not the Excel file): choose your inventory folder (default `Documents/Fairy Goodmothers`) as the folder Cowork works in, so Claude can read the inventory file while it writes through the Google Sheets connector.

## Your files

Progress, the photos Claude looked at, the workbooks and CSVs, and your `Google Sheets directions.md` all stay in the inventory folder, readable only by your account. Updating or removing the plugin keeps them. The Desktop extension uses the same folder, so switching between them keeps your progress.

Photo links work like the album's share link, so Claude doesn't repeat them in chat unless you ask.
