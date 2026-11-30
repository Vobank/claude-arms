"""The X11 backend (Linux world): a pure-stdlib X11 protocol client - GetImage screenshots, XTEST input, EWMH
windows. Runs inside the guest agent in a container / VM with Xvfb; see docs/linux-world.md."""

from .backend import X11Backend, is_supported  # noqa: F401
