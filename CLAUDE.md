# Instructions for Claude in this folder

This folder holds the Fairy Goodmothers dress-inventory tools: the Claude Desktop extension in `desktop/` (an MCP server), the `album-links` command, and their helper modules. All of them read shared Google Photos albums through the Browser Recipes bridge in the volunteer's signed-in browser. See README.md.

- Use the album link, tab ID, or album ID the volunteer gives you. Don't guess any of them. To see candidate tabs, run `browser-recipes tabs`.
- Photo links work like the album share link. Don't print or quote them, album IDs, or CSV contents unless the volunteer asks. Report counts and file paths.
- With the Desktop extension's tools, follow the server's instructions. Go through pending photos one at a time and save each observation before viewing the next. Read only what is printed on tags. Mark a photo link `confirmed` only when the photo shows that dress's number or tag; otherwise mark it `uncertain` with a basis. Never call an inventory complete while photos are pending or need review, and say that the listing covers only the photos the browser has loaded.
- Browser setup goes through the extension's tools. Call `connect_browser` with `confirm=true` only after the volunteer agrees to what it shows. Never change Chrome's or Browser Recipes' settings for her. Never put an unpacked or guessed extension ID in `desktop/store-identity.json`: only the item ID the Chrome Web Store issued for the publisher's listing. Don't set `status` to `published` until the publisher says the listing is published.
- With `./album-links`, report its summary JSON (row count, rows added, file path) and keep rows in file order. That command doesn't pair photos or assign dress IDs, so don't do it on top of its output.
- Don't bulk-download albums. `neo_album.py` ("Download all" through BrowserOS neo) isn't part of the normal workflow. Run it only when the volunteer explicitly asks for a bulk copy and uses BrowserOS neo. Don't move, extract, or delete its ZIP, and don't touch BrowserOS tabs that aren't yours.
- Don't add CSVs, links, album IDs, photos, screenshots, databases, or volunteer names to git. `private/` and `dist/` are ignored for that reason.
- Test with `python3 -m unittest discover -s tests`. The tests use synthetic data only. Build the extension with `python3 desktop/build-mcpb`.
