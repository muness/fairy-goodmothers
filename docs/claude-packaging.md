# Packaging the inventory workflow for volunteers

A volunteer can use a custom plugin on Claude Pro. A practical first command is `/inventory`: paste a donation album link, process its pending photos, and return the enriched CSV. Keep the browser recipes and processed-photo database in the local inventory tools. Put the inventory coordinator’s editable workflow directions in a plugin skill. Changing a column mapping should not require a new browser extension.

## Two ways to deliver the tools

| Where the volunteer works | What she installs |
| --- | --- |
| Claude Desktop chats | `install/fairy-goodmothers-<version>.mcpb`. The workflow lives in the server's instructions and prompts. Chats ignore plugin servers and agents. |
| Claude Cowork | `install/fairy-goodmothers-plugin-<version>.zip`. The same server files, run directly with `python3`, plus the inventory and update-sheet skills and the Haiku `photo-reader` agent. |

She installs one, not both: Cowork also loads Desktop extensions. Both keep the photo checkpoint in the same folder outside the installed package, so an update or a switch keeps her progress. Browser Recipes and its native host need their own one-time setup in the signed-in browser profile either way.

Anthropic's plugin reference allows a relative `.mcpb` in `mcpServers`, and Cowork lists `.mcpb` bundles among the local servers it loads. The plugin still doesn't nest the `.mcpb`. The bundle's inventory folder is a required `user_config` setting, Cowork doesn't prompt for settings, and a bundled server whose required setting has no saved value doesn't start. The plugin instead declares its own `userConfig.inventory_folder` with a default.

[Platform support](https://claude.com/docs/plugins/platform-support.md) · [Plugins reference](https://code.claude.com/docs/en/plugins-reference) · [Cowork network access](https://claude.com/docs/cowork/guide/network-access.md)

## Adding the inventory coordinator’s Google Sheets directions

Claude’s Google Sheets connector can edit an existing Sheet from Desktop Chat. Google Drive handles file discovery and sharing. For volunteers who prefer working inside the spreadsheet, the Claude for Google Workspace sidebar is a separate option. Confirm which surface can access the inventory tools and the target Sheet with her account. No custom Google service or credentials are needed in the charity repo to try the native connector.

A volunteer could start with this instruction and edit it as needed.

> When I ask to sync a donation, use the Sheet and tab I give you. Match on the dress tag in the Inventory Number column. If more than one row matches, put the dress on my review list. Add missing dresses, fill empty product fields on matching rows, and preserve formulas, volunteer notes, and existing values. Show me the proposed additions and conflicts before applying them.

Before the first sync, verify whether the charity reuses dress numbers and whether a season or batch is part of the key. Confirm the destination, header mapping, editable columns, and who should see photo links. Keep those choices with the inventory coordinator’s local directions. If writes become part of the workflow, track each confirmed Sheet update separately from photo completion. A failed write can then retry from the saved inventory without fetching the images again.

[Google Workspace connectors in Claude](https://support.claude.com/en/articles/10166901-use-google-workspace-connectors) · [Claude inside Sheets](https://support.claude.com/en/articles/16951679-use-claude-in-google-docs-sheets-and-slides)

## Sharing with other volunteers

For one coordinator on Pro, send a custom plugin file she can install herself. If the charity later uses Claude Team, an owner can publish a plugin in a private organization marketplace by uploading a ZIP or syncing a private GitHub repository. Members cannot edit a managed plugin, so keep the coordinator’s changing spreadsheet directions in a project instruction or a file she owns.

[Personal plugin installation](https://support.claude.com/en/articles/13837440-use-plugins-in-claude) · [Organization distribution](https://support.claude.com/en/articles/13837433-manage-plugins-for-your-organization)
