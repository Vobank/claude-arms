"""Minimal PNG encoder (standard library only: zlib + struct).

Screenshots arrive from GDI as 32-bit BGRA (or BGRX) top-down rows. We emit an
8-bit truecolour RGB PNG using the "Up" scanline filter. The byte shuffling uses
extended-slice assignment and the filter uses big-integer arithmetic, both of which
run in C, so a 1280x720 encode takes roughly 0.1-0.2 s without numpy.
"""

from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind)
    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def bgra_to_rgb(bgra: bytes, width: int, height: int) -> bytearray:
    """Convert packed BGRA/BGRX pixels to packed RGB."""
    npx = width * height
    if len(bgra) < npx * 4:
        raise ValueError("pixel buffer too small: %d < %d" % (len(bgra), npx * 4))
    if len(bgra) != npx * 4:
        bgra = bgra[: npx * 4]
    rgb = bytearray(npx * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    return rgb


def _up_filtered_rows(mv: memoryview, stride: int, height: int):
    """Scanlines with PNG filter 2 ("Up"); the first row uses filter 0.

    The per-byte ``(row - prev) mod 256`` is computed on whole rows at once with a
    SWAR trick on Python big integers: set the top bit of every byte of ``a`` so no
    borrow can cross a byte boundary, subtract the low 7 bits of ``b``, then repair
    each top bit with ``a7 ^ ~b7``. This runs in C and makes screenshots ~20% smaller
    than unfiltered rows.
    """
    hi = int.from_bytes(b"\x80" * stride, "big")
    lo = int.from_bytes(b"\x7f" * stride, "big")
    prev = None
    for y in range(height):
        row = mv[y * stride:(y + 1) * stride].tobytes()
        a = int.from_bytes(row, "big")
        if prev is None:
            yield b"\x00" + row
        else:
            d = ((a | hi) - (prev & lo)) ^ ((a ^ ~prev) & hi)
            yield b"\x02" + d.to_bytes(stride, "big")
        prev = a


def encode_rgb(rgb: bytes, width: int, height: int, level: int = 6) -> bytes:
    """Encode packed 8-bit RGB pixels (top-down rows) as a PNG file."""
    if width <= 0 or height <= 0:
        raise ValueError("image must have positive dimensions")
    stride = width * 3
    if len(rgb) != stride * height:
        raise ValueError("expected %d bytes of RGB data, got %d" % (stride * height, len(rgb)))
    raw = b"".join(_up_filtered_rows(memoryview(rgb), stride, height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level))
        + _chunk(b"IEND", b"")
    )


def encode_bgra(bgra: bytes, width: int, height: int, level: int = 6) -> bytes:
    """Encode packed BGRA/BGRX pixels (top-down rows) as an RGB PNG file."""
    return encode_rgb(bgra_to_rgb(bgra, width, height), width, height, level)


def solid_png(width: int, height: int, rgb=(32, 32, 32)) -> bytes:
    """A flat-colour PNG; used by the fake backend and tests."""
    return encode_rgb(bytes(rgb) * (width * height), width, height)
