# Fairy Goodmothers Donation Intake (Claude Desktop extension)

Give Claude a shared Google Photos donation album. It goes through the photos one at a time, reads the dress tags, and builds a private inventory CSV with photo links and public retailer details. It saves progress after every photo, so you can stop and pick up later.

## Install (once)

1. Double-click `fairy-goodmothers-<version>.mcpb`. Claude Desktop opens it. Click **Install**.
2. Pick an **Inventory folder**. The default is `Documents/Fairy Goodmothers`.
3. If macOS asks to install the "command line developer tools", click **Install**. They provide the Python the extension runs on.
4. In the browser where you're signed in to Google Photos, Browser Recipes needs its Google Photos recipes installed and access to photos.google.com. Ask Claude to **check setup**. It tells you what, if anything, is missing.

## Use

Start a new chat and say:

> Catalog this donation album: https://photos.google.com/share/…

Or choose **Catalog a donation album** from the **+** menu. Keep the album open in your browser, and scroll to the bottom first so every photo has loaded. Claude tells you where the CSV is saved and which rows need a person to check.

If you stop partway, say "continue the donation album" later. Claude only looks at the photos still to do.

## What stays private

Photos, progress, and CSV files stay in your inventory folder, which only your user account can read. Photo links work like the album's share link, so Claude doesn't repeat them in chat unless you ask.
