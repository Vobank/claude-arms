"""``python -m claude_arms`` - the MCP server (stdio)."""

import sys

from .server import main

if __name__ == "__main__":
    sys.exit(main())
