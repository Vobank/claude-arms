"""Test package. Importing it disables the real host-consent dialog for every test in this process.

A test must never show a real consent window (nobody is there to answer it, and an accidental "Allow" would
hand the real desktop to a test). Tests that need the dialog mock ``consent._show_dialog`` themselves;
anything else that reaches it hits this trap instead.

The trap raises a ``BaseException`` subclass, not an ``Exception``: no ``except Exception`` on the way can
quietly turn it into something else, and ``consent.ask_host_consent`` (which treats every BaseException
but KeyboardInterrupt/SystemExit as "Deny") is tested against exactly that. Every hit is recorded in
:data:`TRAP_HITS`.
"""

from claude_arms import consent as _consent

TRAP_HITS = []


class RealDialogTrap(BaseException):
    """A test tried to show the real host-consent window."""


def _no_real_dialog(*args, **kwargs):
    TRAP_HITS.append(args)
    raise RealDialogTrap("a test tried to show the real host-consent window")


_consent._show_dialog = _no_real_dialog
