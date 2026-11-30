"""``python -m claude_arms`` - the MCP server (stdio)."""

import sys

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":
        from .doctor import main as doctor_main
        sys.exit(doctor_main(sys.argv[2:]))
    from .server import main
    sys.exit(main())
