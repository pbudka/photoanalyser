"""EXIF extraction (read-only) for JPG and NEF via exifread."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import exifread

from .models import PhotoMeta


def _s(tags: dict, name: str) -> str | None:
    t = tags.get(name)
    if t is None:
        return None
    s = str(t).strip().strip("\x00")
    return s or None


def _ratio(tags: dict, name: str) -> str | None:
    t = tags.get(name)
    if t is None:
        return None
    try:
        v = t.values[0]
        return f"{float(v.num) / float(v.den):.4g}"
    except Exception:
        return _s(tags, name)


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.strptime(value[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return dt if dt.year > 1970 else None


def read_meta(path: Path) -> PhotoMeta:
    with open(path, "rb") as f:
        tags = exifread.process_file(f, details=False)
    subsec = _s(tags, "EXIF SubSecTimeOriginal")
    return PhotoMeta(
        make=_s(tags, "Image Make"),
        model=_s(tags, "Image Model"),
        captured=_parse_time(_s(tags, "EXIF DateTimeOriginal")),
        subsec=subsec if subsec and subsec.isdigit() else None,
        lens=_s(tags, "EXIF LensModel"),
        exposure=_s(tags, "EXIF ExposureTime"),
        fnumber=_ratio(tags, "EXIF FNumber"),
        iso=_s(tags, "EXIF ISOSpeedRatings"),
        width=_int(tags, "EXIF ExifImageWidth"),
        height=_int(tags, "EXIF ExifImageLength"),
    )


def _int(tags: dict, name: str) -> int | None:
    try:
        return int(str(tags[name]))
    except (KeyError, ValueError):
        return None
