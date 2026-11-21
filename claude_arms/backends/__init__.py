"""Backends: ``win32`` (a real Windows desktop), ``remote`` (a guest agent over HTTP), ``fake`` (tests)."""

from .base import Backend, BackendError, BackendUnavailable, Capture  # noqa: F401
