# Instructions for Claude in this folder

This folder holds `album-links`, a small tool for the Fairy Goodmothers dress inventory. It lists the photos in a shared Google Photos album through the Browser Recipes bridge. See README.md.

- Run `./album-links` with the tab ID or album ID the volunteer gives you. Don't guess either one. To see candidate tabs, run `browser-recipes tabs`.
- Report the summary JSON: row count, rows added, and file path. Don't print or quote photo links unless the volunteer asks. Treat them like the album share link.
- `neo_album.py` is optional. Run it only with the album link the volunteer gives you, and only when they use BrowserOS neo. Report `entries`, the album's photo count if you know it, and the staged file path. Don't move, extract, or delete the ZIP, and don't touch BrowserOS tabs that aren't yours.
- Keep rows in file order. Don't pair photos, group them into dresses, assign dress IDs, or describe the dresses. This tool doesn't do any of that, and the volunteer hasn't asked you to.
- Don't add CSVs, links, album IDs, screenshots, or volunteer names to git. `private/` is ignored for that reason.
- Test with `python3 -m unittest discover -s tests`. The tests use synthetic fixtures only.
