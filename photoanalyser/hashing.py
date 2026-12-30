"""Exact (SHA-256) and perceptual (dHash, pHash) hashing. Files are opened read-only."""
from __future__ import annotations

import hashlib
import math
import statistics
from pathlib import Path

from PIL import Image, ImageOps

_RES = Image.Resampling.LANCZOS
# cos table for the 8 lowest DCT frequencies over 32 samples
_COS = [[math.cos((2 * x + 1) * u * math.pi / 64) for x in range(32)] for u in range(8)]


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _dhash(gray: Image.Image) -> int:
    px = gray.resize((9, 8), _RES).tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            if px[y * 9 + x] > px[y * 9 + x + 1]:
                bits |= 1 << (y * 8 + x)
    return bits


def _phash(gray: Image.Image) -> int:
    px = gray.resize((32, 32), _RES).tobytes()
    rows = [[sum(px[y * 32 + x] * _COS[u][x] for x in range(32)) for u in range(8)]
            for y in range(32)]
    coef = [[sum(rows[y][u] * _COS[v][y] for y in range(32)) for u in range(8)]
            for v in range(8)]
    flat = [coef[v][u] for v in range(8) for u in range(8)]
    med = statistics.median(flat[1:])  # ignore the DC term
    bits = 0
    for i, c in enumerate(flat):
        if c > med:
            bits |= 1 << i
    return bits


def perceptual_hashes(path: Path) -> tuple[int, int, tuple[int, int]]:
    """Return (dhash, phash, (width, height)) with EXIF orientation applied."""
    with Image.open(path) as img:
        w, h = img.size
        if img.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            w, h = h, w
        img.draft("L", (256, 256))  # fast, reduced-size JPEG decode
        gray = ImageOps.exif_transpose(img).convert("L")
        return _dhash(gray), _phash(gray), (w, h)
