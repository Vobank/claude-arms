"""Test package. Importing it disables the real host-consent dialog for every test in this process.

A test must never show a real MessageBox (nobody is there to answer it, and an accidental "Yes" would
hand the real desktop to a test). Tests that need the dialog mock ``consent._message_box`` themselves;
anything else that reaches it gets an error, which ``ask_host_consent`` treats as "No".
"""

from claude_arms import consent as _consent


def _no_real_dialog(text, title, flags):
    raise AssertionError("a test tried to show the real host-consent MessageBox")


_consent._message_box = _no_real_dialog
