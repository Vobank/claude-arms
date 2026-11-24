"""The ``world`` backend: forwards everything to a guest agent over HTTP (stdlib http.client)."""

from __future__ import annotations

import base64
import http.client
import json
import socket
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from .base import AbortCheck, Backend, BackendError, BackendUnavailable, Capture, Refused
from ..geometry import Monitor, Rect
from ..sanitize import UNTRUSTED, clean

MAX_RESPONSE = 64 * 1024 * 1024

Resolver = Callable[[], Optional[Tuple[str, str]]]


def _count(v) -> int:
    """A counter from the world agent: a small non-negative integer, else 0."""
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 1 << 20 else 0


class AuthFailed(BackendUnavailable):
    pass


def parse_url(url: str) -> Tuple[str, int]:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname or parts.path not in ("", "/") or parts.query \
            or parts.username or parts.password:
        raise BackendError("world URL must look like http://<ip>:<port> (got %r)" % url)
    try:
        port = parts.port or 80
    except ValueError:
        raise BackendError("bad port in world URL %r" % url)
    return parts.hostname, port


class RemoteBackend(Backend):
    """Talks to ``python -m claude_arms.guest``. Coordinates are physical pixels of the guest."""

    name = "world"

    def __init__(self, url: str, token: str, timeout: float = 30.0, resolver: Optional[Resolver] = None) -> None:
        self._set(url, token)
        self.timeout = timeout
        self.resolver = resolver

    def _set(self, url: str, token: str) -> None:
        self.host, self.port = parse_url(url)
        if not token:
            raise BackendError("no token for the world agent")
        self.url, self.token = url, token

    # --- transport ---
    def _raw(self, method: str, path: str, body: Optional[Dict], timeout: float) -> Dict:
        data = None
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            try:
                conn.request(method, path, body=data, headers=headers)
            except (ConnectionRefusedError, ConnectionResetError, socket.gaierror) as e:
                raise BackendUnavailable("the parallel world's agent is not reachable at %s (%s)" % (self.url, e))
            except socket.timeout:
                raise BackendUnavailable("the parallel world's agent at %s did not accept the connection in time"
                                         % self.url)
            except OSError as e:
                raise BackendUnavailable("cannot reach the parallel world's agent at %s (%s)" % (self.url, e))
            try:
                resp = conn.getresponse()
                raw = resp.read(MAX_RESPONSE + 1)
            except (socket.timeout, OSError, http.client.HTTPException) as e:
                err = BackendError("the parallel world did not answer %s in time (%s). The action may or may "
                                   "not have happened: take a screenshot before retrying." % (path, e))
                err.maybe_done = True  # type: ignore[attr-defined]
                raise err
        finally:
            conn.close()
        if len(raw) > MAX_RESPONSE:
            raise BackendError("response from the world agent is too large")
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise BackendError("the world agent sent an invalid response (HTTP %d)" % resp.status)
        if resp.status == 401:
            raise AuthFailed("the world agent rejected the token (it may have restarted)")
        if resp.status != 200:
            msg = payload.get("error") if isinstance(payload, dict) else None
            if msg:  # written inside the world, which may be compromised
                raise (Refused if resp.status == 422 else BackendError)("world agent error (HTTP %d) [%s]: <<%s>>" % (resp.status, UNTRUSTED, clean(msg, 300)))
            raise BackendError("world: HTTP %d" % resp.status)
        if not isinstance(payload, dict):
            raise BackendError("the world agent sent an unexpected response")
        return payload

    def call(self, method: str, path: str, body: Optional[Dict] = None, timeout: Optional[float] = None) -> Dict:
        t = self.timeout if timeout is None else timeout
        try:
            return self._raw(method, path, body, t)
        except BackendUnavailable:
            # Never delivered (refused/401): safe to retry once if the agent moved or restarted.
            fresh = self.resolver() if self.resolver else None
            if not fresh or fresh == (self.url, self.token):
                raise
            self._set(*fresh)
            return self._raw(method, path, body, t)

    # --- Backend API ---
    def info(self) -> Dict:
        return self.call("GET", "/v1/info", timeout=min(self.timeout, 5.0))

    def monitors(self) -> List[Monitor]:
        mons = self.info().get("monitors") or []
        try:
            return [Monitor.from_dict(m) for m in mons]
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise BackendError("the world agent reported malformed monitor data")

    def capture(self, src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
        r = self.call("POST", "/v1/capture", {"src": src.to_list(), "width": width, "height": height,
                                              "cursor": cursor})
        try:
            data = base64.b64decode(r["png"], validate=True)
            w, h = int(r["width"]), int(r["height"])
        except (KeyError, TypeError, ValueError):
            raise BackendError("the world agent sent a malformed screenshot")
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or (w, h) != (width, height):
            raise BackendError("the world agent sent an unexpected image")
        return Capture(data, w, h, bool(r.get("blank")))

    def cursor_pos(self) -> Tuple[int, int]:
        c = self.info().get("cursor")
        if c is None:
            return 0, 0
        if not (isinstance(c, list) and len(c) == 2
                and all(isinstance(v, int) and not isinstance(v, bool) and abs(v) < 1 << 31 for v in c)):
            raise BackendError("the world agent reported a malformed cursor position")
        return c[0], c[1]

    def move(self, x: int, y: int) -> None:
        self.call("POST", "/v1/move", {"x": x, "y": y})

    def click(self, x: int, y: int, button: str = "left", count: int = 1,
              modifiers: Sequence[str] = (), between: Optional[AbortCheck] = None) -> None:
        # the world is disposable: ``between`` (a host check) is accepted and ignored, like ``abort`` below
        self.call("POST", "/v1/click", {"x": x, "y": y, "button": button, "count": count,
                                        "modifiers": list(modifiers)})

    # The world is disposable: its input loops are not interrupted (``abort`` is accepted and ignored).
    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left",
             abort: Optional[AbortCheck] = None) -> None:
        self.call("POST", "/v1/drag", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "button": button})

    def scroll(self, x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
        self.call("POST", "/v1/scroll", {"x": x, "y": y, "dx": dx, "dy": dy})

    def press_keys(self, combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
        self.call("POST", "/v1/keys", {"combos": combos})

    def type_text(self, text: str, abort: Optional[AbortCheck] = None) -> None:
        self.call("POST", "/v1/type", {"text": text}, timeout=max(self.timeout, 30.0 + len(text) / 50.0))

    def list_windows(self) -> List[Dict]:
        wins = self.call("GET", "/v1/windows").get("windows")
        if wins is None:
            return []
        if not isinstance(wins, list):
            raise BackendError("the world agent sent a malformed window list")
        return [w for w in wins if isinstance(w, dict)]  # entries are re-validated by the caller

    def foreground_info(self) -> Optional[Dict]:
        """The world's foreground window (``process``, ``title``; ``class`` unknown) from the guest's window list: the
        one entry marked ``active`` (exactly GetForegroundWindow). A guest that reports ``active`` but has no such
        entry (the foreground window is not listed - an untitled or tool-window dialog) gives None, never its owner;
        only an older guest without ``active`` falls back to the one entry marked ``foreground`` (which also marks the
        owner of a dialog - two entries then give None). None as well for several or malformed entries (callers then
        refuse what needs it, e.g. recording or replaying a typing step of a recipe). Untrusted text."""
        try:
            wins = self.list_windows()
        except BackendError:
            return None
        key = "active" if any("active" in w for w in wins) else "foreground"
        fg = [w for w in wins if w.get(key) is True]
        if len(fg) != 1:
            return None
        proc, title = fg[0].get("process"), fg[0].get("title")
        if not isinstance(proc, str) or not proc or not isinstance(title, str):
            return None
        return {"process": proc, "title": title, "class": ""}

    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        body = {k: v for k, v in (("title", title), ("process", process)) if v}
        w = self.call("POST", "/v1/focus", body).get("window")
        if w is None:
            return {}
        if not isinstance(w, dict):
            raise BackendError("the world agent sent a malformed window")
        return dict(w)

    def ui_elements(self, query: Dict, window_check=None) -> Dict:
        # The guest checks the window itself (protected windows) and walks the tree within the query's timeout; the
        # answer comes from a world that may be compromised, so its shape is checked here and every string is
        # cleaned again by the tool layer.
        r = self.call("POST", "/v1/elements", {"query": query}, timeout=float(query.get("timeout") or 4.0) + 15.0)
        win, els, trunc = r.get("window"), r.get("elements"), r.get("truncated")
        if not isinstance(win, dict) or not isinstance(els, list):
            raise BackendError("the world agent sent a malformed element list")
        if window_check is not None:
            window_check(dict(win))
        return {"window": dict(win), "elements": [e for e in els[:1000] if isinstance(e, dict)],
                "truncated": [t for t in trunc if isinstance(t, str)][:8] if isinstance(trunc, list) else [],
                "visited": r.get("visited") if isinstance(r.get("visited"), int) else None,
                "skipped_foreign": _count(r.get("skipped_foreign")), "errors": _count(r.get("errors"))}

    def element_at_point_matches(self, runtime_id, x: int, y: int, exact: bool = False,
                                 element_id: Optional[str] = None) -> bool:
        # Answered by the guest (the one that walked the tree and made the ids, and compares the identity hash with
        # its own key); anything but a plain true refuses.
        # ``exact`` is kept only for the wire echo (the guest echoes it and an old guest does not); click_element
        # always asks for the default (descendants through passive elements).
        if not element_id:
            raise BackendError("the point check needs the element id (its identity is compared in the world)")
        r = self.call("POST", "/v1/element_at_point",
                      {"runtime_id": list(runtime_id), "x": int(x), "y": int(y), "exact": bool(exact),
                       "element_id": element_id}, timeout=20.0)
        if not isinstance(r, dict) or not isinstance(r.get("match"), bool):
            raise BackendError("the world agent sent a malformed point check")
        if r.get("exact") is not bool(exact) or r.get("runtime_id") != list(runtime_id) or r.get("passive") is not True                 or r.get("element_id") != element_id:
            # an old guest knows neither "exact" nor the passive-path rule (it would allow any descendant) nor the
            # identity hash (a shifted positional RuntimeId would pass) and echoes nothing
            raise BackendError("the world agent did not confirm the strict point check; the guest is out of date: "
                               "update the world and try again")
        return r["match"]

    def shutdown(self, os_shutdown: bool) -> Dict:
        return self.call("POST", "/v1/shutdown", {"os": os_shutdown}, timeout=10.0)
