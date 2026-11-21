"""A tiny, strict PNG decoder for tests (8-bit RGB/RGBA, non-interlaced, all 5 filters)."""

import struct
import zlib

SIG = b"\x89PNG\r\n\x1a\n"


class PNGError(ValueError):
    pass


def chunks(data):
    if not data.startswith(SIG):
        raise PNGError("bad signature")
    pos = len(SIG)
    out = []
    while pos < len(data):
        if pos + 8 > len(data):
            raise PNGError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length:
            raise PNGError("truncated chunk")
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise PNGError("CRC mismatch in %r" % kind)
        out.append((kind, body))
        pos += 12 + length
    if not out or out[0][0] != b"IHDR" or out[-1][0] != b"IEND":
        raise PNGError("IHDR must be first and IEND last")
    return out


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode(data):
    """Return (width, height, rows) where rows is a list of bytes (RGB or RGBA)."""
    cs = chunks(data)
    w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", cs[0][1])
    if depth != 8 or ctype not in (2, 6) or comp or filt or inter:
        raise PNGError("unsupported PNG variant")
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(b"".join(b for k, b in cs if k == b"IDAT"))
    stride = w * bpp
    if len(raw) != h * (stride + 1):
        raise PNGError("bad image data length")
    rows = []
    prev = bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 0:
                pass
            elif f == 1:
                line[i] = (line[i] + a) & 0xFF
            elif f == 2:
                line[i] = (line[i] + b) & 0xFF
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif f == 4:
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
            else:
                raise PNGError("bad filter %d" % f)
        rows.append(bytes(line))
        prev = line
    return w, h, rows
