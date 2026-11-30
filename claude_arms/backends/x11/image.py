"""Image helpers for the X11 backend: scaling and a cursor overlay (pure Python; the hot loops run in C).

X has no StretchBlt, so the backend scales itself: every destination pixel is the average of a 2x2 grid of samples
taken at 1/4 and 3/4 of its source span. Rows are gathered with one ``itemgetter`` call each and averaged with
byte-wise SWAR arithmetic on big integers, so a 2560x1440 -> 1280x720 scale takes a fraction of a second.
"""

from __future__ import annotations

from operator import itemgetter
from typing import Dict, List, Tuple


def _taps(src: int, dst: int) -> Tuple[List[int], List[int]]:
    a: List[int] = []
    b: List[int] = []
    for i in range(dst):
        lo = i * src / dst
        span = src / dst
        a.append(min(src - 1, int(lo + span * 0.25)))
        b.append(min(src - 1, int(lo + span * 0.75)))
    return a, b


def resize_rgb(rgb: bytes, sw: int, sh: int, dw: int, dh: int) -> bytes:
    """Packed RGB ``sw`` x ``sh`` -> ``dw`` x ``dh`` (2x2 supersampled; nearest-neighbour when enlarging)."""
    if sw <= 0 or sh <= 0 or dw <= 0 or dh <= 0:
        raise ValueError("image sizes must be positive")
    if len(rgb) != sw * sh * 3:
        raise ValueError("expected %d bytes of RGB, got %d" % (sw * sh * 3, len(rgb)))
    if (sw, sh) == (dw, dh):
        return bytes(rgb)
    xa, xb = _taps(sw, dw)
    ya, yb = _taps(sh, dh)
    ga = itemgetter(*[3 * x + c for x in xa for c in range(3)])
    gb = itemgetter(*[3 * x + c for x in xb for c in range(3)])
    n = dw * 3
    low7 = int.from_bytes(b"\x7f" * n, "little")
    src = bytes(rgb)
    stride = sw * 3

    def avg(p: int, q: int) -> int:  # per byte floor((p + q) / 2), no carries between bytes
        return (p & q) + (((p ^ q) >> 1) & low7)

    cache: Dict[int, int] = {}

    def hrow(y: int) -> int:
        v = cache.get(y)
        if v is None:
            row = src[y * stride:(y + 1) * stride]
            v = avg(int.from_bytes(bytes(ga(row)), "little"), int.from_bytes(bytes(gb(row)), "little"))
            if len(cache) > 8:
                cache.clear()
            cache[y] = v
        return v

    out = bytearray()
    for j in range(dh):
        out += avg(hrow(ya[j]), hrow(yb[j])).to_bytes(n, "little")
    return bytes(out)


# A classic arrow: X = black outline, . = white fill.
ARROW = (
    "X",
    "XX",
    "X.X",
    "X..X",
    "X...X",
    "X....X",
    "X.....X",
    "X......X",
    "X.......X",
    "X........X",
    "X.....XXXXX",
    "X..X..X",
    "X.X X..X",
    "XX  X..X",
    "X    X..X",
    "     X..X",
    "      XX",
)


def draw_cursor(rgb: bytearray, width: int, height: int, x: int, y: int) -> None:
    """Draw the arrow with its hot spot at (x, y) into packed RGB (clipped to the image)."""
    for dy, line in enumerate(ARROW):
        py = y + dy
        if not 0 <= py < height:
            continue
        for dx, ch in enumerate(line):
            px = x + dx
            if ch == " " or not 0 <= px < width:
                continue
            o = (py * width + px) * 3
            rgb[o:o + 3] = b"\x00\x00\x00" if ch == "X" else b"\xff\xff\xff"
