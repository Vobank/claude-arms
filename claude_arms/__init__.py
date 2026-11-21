"""claude-arms: hands and eyes for Claude Code.

Screenshots plus mouse/keyboard control, either in a *parallel world* (a separate
Windows desktop such as Windows Sandbox or a VM, the recommended default) or on the
real desktop (opt-in only).

Standard library only. The MCP server entry point is ``python -m claude_arms``;
the guest agent that runs inside the parallel world is ``python -m claude_arms.guest``.
"""

__version__ = "0.1.0"

PROTOCOL_NAME = "claude-arms"
