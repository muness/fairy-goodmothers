# Packaging the inventory workflow for volunteers

A volunteer can use a custom plugin on Claude Pro. A practical first command is `/inventory`: paste a donation album link, process its pending photos, and return the enriched CSV. Keep the browser recipes and processed-photo database in the local inventory tools. Put the inventory coordinator’s editable workflow directions in a plugin skill. Changing a column mapping should not require a new browser extension.

## Two ways to deliver the tools

| Where the volunteer works | What to package |
| --- | --- |
| Claude Desktop Chat | Install the local tool server as a desktop extension (`.mcpb`). Add an inventory skill for the volunteer-facing instructions. A plugin’s embedded local server runs in Cowork and Claude Code. |
| Claude Cowork | Package the inventory skill and local server together. Anthropic’s plugin manifest supports a relative `.mcpb` in `mcpServers`. Verify installation and browser bridge access on the inventory coordinator’s computer before making this the default. |

A Cowork plugin could contain `.claude-plugin/plugin.json`, `skills/inventory/SKILL.md`, and the inventory server bundle. Store the photo checkpoint in a durable user folder outside the installed plugin so an update keeps the inventory coordinator’s progress. The same checkpoint should serve either entry point on one computer. Browser Recipes and its native host need their own one-time setup in the signed-in browser profile.

[Claude plugins and plan support](https://support.claude.com/en/articles/13837440-use-plugins-in-claude) · [Desktop extensions](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop) · [Plugin manifest and bundled servers](https://code.claude.com/docs/en/plugins/manifest-reference)

## Adding the inventory coordinator’s Google Sheets directions

Claude’s Google Sheets connector can edit an existing Sheet from Desktop Chat. Google Drive handles file discovery and sharing. For volunteers who prefer working inside the spreadsheet, the Claude for Google Workspace sidebar is a separate option. Confirm which surface can access the inventory tools and the target Sheet with her account. No custom Google service or credentials are needed in the charity repo to try the native connector.

A volunteer could start with this instruction and edit it as needed.

> When I ask to sync a donation, use the Sheet and tab I give you. Match on the dress tag in the Inventory Number column. If more than one row matches, put the dress on my review list. Add missing dresses, fill empty product fields on matching rows, and preserve formulas, volunteer notes, and existing values. Show me the proposed additions and conflicts before applying them.

Before the first sync, verify whether the charity reuses dress numbers and whether a season or batch is part of the key. Confirm the destination, header mapping, editable columns, and who should see photo links. Keep those choices with the inventory coordinator’s local directions. If writes become part of the workflow, track each confirmed Sheet update separately from photo completion. A failed write can then retry from the saved inventory without fetching the images again.

[Google Workspace connectors in Claude](https://support.claude.com/en/articles/10166901-use-google-workspace-connectors) · [Claude inside Sheets](https://support.claude.com/en/articles/16951679-use-claude-in-google-docs-sheets-and-slides)

## Sharing with other volunteers

For one coordinator on Pro, send a custom plugin file she can install herself. If the charity later uses Claude Team, an owner can publish a plugin in a private organization marketplace by uploading a ZIP or syncing a private GitHub repository. Members cannot edit a managed plugin, so keep the coordinator’s changing spreadsheet directions in a project instruction or a file she owns.

[Personal plugin installation](https://support.claude.com/en/articles/13837440-use-plugins-in-claude) · [Organization distribution](https://support.claude.com/en/articles/13837433-manage-plugins-for-your-organization)
