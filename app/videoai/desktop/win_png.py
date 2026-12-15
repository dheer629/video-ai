"""Tiny PNG writer usable on any OS (win.py has the Windows capture)."""
import struct
import zlib


def blank_png(w: int, h: int, rgb=(240, 240, 240)) -> bytes:
    row = b"\x00" + bytes(rgb) * w
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b""))
