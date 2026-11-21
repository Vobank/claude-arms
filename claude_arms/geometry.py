"""Coordinate spaces and the "last screenshot" mapping.

There are two coordinate spaces:

* **physical** - real device pixels on the (virtual) desktop, as used by Win32 when
  the process is per-monitor DPI aware. Monitors left of / above the primary one
  have negative coordinates.
* **image** - pixels of the last screenshot returned to the model. Screenshots are
  downscaled so that their long side is at most ``max_side``.

Every coordinate the model sends is in image space of the last screenshot (the
*view*). A :class:`View` remembers which physical rectangle was captured and at what
size, so the mapping is exact even when the screenshot was scaled or zoomed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple


class GeometryError(ValueError):
    """A coordinate or region the model passed is not usable."""


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def intersect(self, other: "Rect") -> Optional["Rect"]:
        x1, y1 = max(self.x, other.x), max(self.y, other.y)
        x2, y2 = min(self.right, other.right), min(self.bottom, other.bottom)
        if x2 <= x1 or y2 <= y1:
            return None
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def to_list(self) -> List[int]:
        return [self.x, self.y, self.w, self.h]

    @classmethod
    def from_list(cls, seq: Sequence[int]) -> "Rect":
        if len(seq) != 4:
            raise GeometryError("a rectangle needs exactly 4 numbers: [x, y, width, height]")
        x, y, w, h = (int(round(float(v))) for v in seq)
        return cls(x, y, w, h)

    @staticmethod
    def union(rects: Iterable["Rect"]) -> "Rect":
        rects = list(rects)
        if not rects:
            raise GeometryError("no monitors")
        x1 = min(r.x for r in rects)
        y1 = min(r.y for r in rects)
        x2 = max(r.right for r in rects)
        y2 = max(r.bottom for r in rects)
        return Rect(x1, y1, x2 - x1, y2 - y1)


@dataclass(frozen=True)
class Monitor:
    index: int  # 1-based, primary monitor is always 1
    rect: Rect
    primary: bool = False
    dpi: int = 96

    def to_dict(self) -> dict:
        return {"index": self.index, "rect": self.rect.to_list(), "primary": self.primary,
                "dpi": self.dpi, "scale_percent": round(self.dpi * 100 / 96)}

    @classmethod
    def from_dict(cls, d: dict) -> "Monitor":
        return cls(int(d["index"]), Rect.from_list(d["rect"]), bool(d.get("primary")), int(d.get("dpi", 96)))


def order_monitors(raw: Iterable[Tuple[Rect, bool, int]]) -> List[Monitor]:
    """Number monitors: primary first, then left-to-right, top-to-bottom."""
    items = sorted(raw, key=lambda t: (not t[1], t[0].x, t[0].y))
    return [Monitor(i + 1, r, p, d) for i, (r, p, d) in enumerate(items)]


def scaled_size(w: int, h: int, max_side: int) -> Tuple[int, int]:
    """Size of a capture of ``w`` x ``h`` physical pixels. Never upscales."""
    if w <= 0 or h <= 0:
        raise GeometryError("empty capture area")
    scale = min(1.0, float(max_side) / max(w, h)) if max_side > 0 else 1.0
    return max(1, int(round(w * scale))), max(1, int(round(h * scale)))


@dataclass(frozen=True)
class View:
    """The geometry of one screenshot: which physical area, at which image size."""

    src: Rect
    width: int
    height: int
    monitor: int = 1  # 0 = all monitors

    @property
    def scale(self) -> float:
        return self.width / float(self.src.w)

    def to_physical(self, x: float, y: float) -> Tuple[int, int]:
        """Map an image pixel of this view to the physical pixel under its centre."""
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            raise GeometryError("coordinates must be numbers")
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise GeometryError(
                "(%g, %g) is outside the last screenshot (%dx%d). Coordinates are pixels of "
                "the most recent screenshot; take a new screenshot if unsure." % (x, y, self.width, self.height))
        px = self.src.x + int((x + 0.5) * self.src.w / self.width)
        py = self.src.y + int((y + 0.5) * self.src.h / self.height)
        return min(px, self.src.right - 1), min(py, self.src.bottom - 1)

    def to_image(self, px: float, py: float) -> Tuple[int, int]:
        """Map a physical pixel to the image pixel that shows it (may fall outside)."""
        x = (px - self.src.x + 0.5) * self.width / self.src.w - 0.5
        y = (py - self.src.y + 0.5) * self.height / self.src.h - 0.5
        return int(round(x)), int(round(y))

    def rect_to_image(self, r: Rect) -> Optional[List[int]]:
        """A physical rectangle in image coordinates, clipped to the view; None if not visible."""
        vis = r.intersect(self.src)
        if vis is None:
            return None
        x1 = (vis.x - self.src.x) * self.width / self.src.w
        y1 = (vis.y - self.src.y) * self.height / self.src.h
        x2 = (vis.right - self.src.x) * self.width / self.src.w
        y2 = (vis.bottom - self.src.y) * self.height / self.src.h
        return [int(x1), int(y1), max(1, int(round(x2 - x1))), max(1, int(round(y2 - y1)))]

    def region_to_physical(self, region: Rect) -> Rect:
        """An image-space region of this view as a physical rectangle (clipped)."""
        if region.w <= 0 or region.h <= 0:
            raise GeometryError("region width and height must be positive")
        clipped = region.intersect(Rect(0, 0, self.width, self.height))
        if clipped is None:
            raise GeometryError("region %s is outside the last screenshot (%dx%d)"
                                % (region.to_list(), self.width, self.height))
        sx = self.src.w / float(self.width)
        sy = self.src.h / float(self.height)
        x1 = self.src.x + int(clipped.x * sx)
        y1 = self.src.y + int(clipped.y * sy)
        x2 = self.src.x + int(round(clipped.right * sx))
        y2 = self.src.y + int(round(clipped.bottom * sy))
        x2, y2 = min(max(x2, x1 + 1), self.src.right), min(max(y2, y1 + 1), self.src.bottom)
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def to_dict(self) -> dict:
        return {"src": self.src.to_list(), "width": self.width, "height": self.height, "monitor": self.monitor}


def monitor_rect(monitors: Sequence[Monitor], index: int) -> Rect:
    if not monitors:
        raise GeometryError("no monitors reported")
    if index == 0:
        return Rect.union(m.rect for m in monitors)
    for m in monitors:
        if m.index == index:
            return m.rect
    raise GeometryError("monitor %d does not exist; there are %d monitor(s) (0 = all)" % (index, len(monitors)))


def full_view(monitors: Sequence[Monitor], index: int, max_side: int) -> View:
    src = monitor_rect(monitors, index)
    w, h = scaled_size(src.w, src.h, max_side)
    return View(src, w, h, index)


def zoom_view(base: View, region: Rect, max_side: int) -> View:
    """A view of ``region`` (image coordinates of ``base``) at native-or-smaller scale."""
    src = base.region_to_physical(region)
    w, h = scaled_size(src.w, src.h, max_side)
    return View(src, w, h, base.monitor)
