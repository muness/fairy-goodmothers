#!/usr/bin/env python3
"""Fairy Goodmothers MCP server for Claude Desktop (stdio). Standard library only, Python 3.9+.

  python3 desktop/server/fgm_server.py          # from a checkout; data goes to private/
  (installed as a Claude Desktop extension, Desktop starts it and sets FGM_DATA_DIR)

Optional modules are found next to this file (inside the .mcpb bundle) or at the
repository root (in a checkout): enrichment.py (retailer lookup) and
neo_album.py (BrowserOS neo album download).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for path in (HERE, REPO):
    if path not in sys.path:
        sys.path.append(path)
sys.path.insert(0, HERE)

if sys.version_info < (3, 9):
    sys.stderr.write("Fairy Goodmothers needs Python 3.9 or newer.\n")
    sys.exit(1)

from fgm import __version__  # noqa: E402
from fgm.mcp import Server  # noqa: E402
from fgm.tools import INSTRUCTIONS, PROMPTS, TOOLS  # noqa: E402


def main():
    if "--version" in sys.argv:
        print(__version__)
        return 0
    os.umask(0o077)
    Server("fairy-goodmothers", __version__, "Fairy Goodmothers donation intake", INSTRUCTIONS, TOOLS,
           PROMPTS).serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
