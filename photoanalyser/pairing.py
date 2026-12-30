"""Group files of the original archive into logical photos.

A photo is identified by (directory, basename). The name alone is not trusted: when both the
NEF and the JPG have EXIF capture data and they disagree, they are NOT paired.

XMP (Adobe Camera Raw) and PP3 (RawTherapee) sidecars are never parsed. Their presence only
marks the NEF as already processed; a JPG next to it means the processing produced a result.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .config import Config
from .models import FileEntry, FileInfo, Kind

PAIR_TOLERANCE_S = 2.0


@dataclass
class Photo:
    directory: str
    stem: str
    nef: FileEntry | None = None
    jpgs: list[FileEntry] = field(default_factory=list)
    xmps: list[FileEntry] = field(default_factory=list)
    pp3s: list[FileEntry] = field(default_factory=list)
    pair_status: str = ""   # confirmed | name-only | conflict | nef-only | jpg-only | orphan-sidecar
    notes: list[str] = field(default_factory=list)

    @property
    def processing(self) -> str:
        """unprocessed | acr | rt | acr+rt (only meaningful when there is a NEF)."""
        if self.xmps and self.pp3s:
            return "acr+rt"
        if self.xmps:
            return "acr"
        if self.pp3s:
            return "rt"
        return "unprocessed"

    @property
    def has_result_jpg(self) -> bool:
        return bool(self.jpgs) and self.nef is not None

    @property
    def top_folder(self) -> str:
        return self.directory.split("/")[0] if self.directory else "."


def _sidecar_stem(entry: FileEntry) -> str:
    stem = entry.stem
    if stem.lower().endswith(".nef"):  # X.NEF.xmp / X.NEF.pp3
        stem = stem[:-4]
    return stem


def _compare(nef: FileInfo | None, jpg: FileInfo | None) -> str:
    """'confirmed' | 'conflict' | 'name-only' using EXIF only."""
    a = nef.meta if nef else None
    b = jpg.meta if jpg else None
    if not a or not b:
        return "name-only"
    if a.model and b.model and a.model != b.model:
        return "conflict"
    if a.captured and b.captured:
        return ("confirmed" if abs((a.captured - b.captured).total_seconds()) <= PAIR_TOLERANCE_S
                else "conflict")
    return "name-only"


def build_photos(entries: list[FileEntry], infos: dict[str, FileInfo], cfg: Config) -> list[Photo]:
    groups: dict[tuple[str, str], Photo] = {}

    def group(e: FileEntry, stem: str) -> Photo:
        key = (e.directory, stem.lower())
        if key not in groups:
            groups[key] = Photo(e.directory, stem)
        return groups[key]

    for e in entries:
        if e.kind is Kind.NEF:
            g = group(e, e.stem)
            if g.nef is None:
                g.nef = e
            else:
                g.notes.append(f"duplicate NEF name: {e.name}")
        elif e.kind is Kind.JPG:
            group(e, e.stem).jpgs.append(e)
        elif e.kind is Kind.XMP:
            group(e, _sidecar_stem(e)).xmps.append(e)
        elif e.kind is Kind.PP3:
            group(e, _sidecar_stem(e)).pp3s.append(e)

    photos: list[Photo] = []
    for g in groups.values():
        if g.nef and g.jpgs:
            statuses = {_compare(infos.get(g.nef.key), infos.get(j.key)) for j in g.jpgs}
            if "conflict" in statuses:
                # same name, different photographs: keep them apart
                g.pair_status = "nef-only"
                g.notes.append("a same-named JPG exists but its EXIF disagrees; not paired")
                photos.append(g)
                photos.append(Photo(g.directory, g.stem, jpgs=g.jpgs, pair_status="jpg-only",
                                    notes=["same name as a NEF whose EXIF disagrees"]))
                g.jpgs = []
                continue
            g.pair_status = "confirmed" if statuses == {"confirmed"} else "name-only"
        elif g.nef:
            g.pair_status = "nef-only"
        elif g.jpgs:
            g.pair_status = "jpg-only"
        else:
            g.pair_status = "orphan-sidecar"
        photos.append(g)
    photos.sort(key=lambda p: (p.directory, p.stem.lower()))
    return photos


def processing_summary(photos: list[Photo]) -> dict[str, dict[str, int]]:
    """Per top-level folder (and "TOTAL") counts describing how far RAW processing has gone."""
    keys = ("photos", "nef", "unprocessed", "acr", "rt", "acr+rt", "processed",
            "processed_with_jpg", "processed_no_jpg", "unprocessed_with_jpg",
            "jpg_only", "orphan_sidecars")
    out: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(keys, 0))

    for p in photos:
        for bucket in (out[p.top_folder], out["TOTAL"]):
            bucket["photos"] += 1
            if p.nef:
                bucket["nef"] += 1
                bucket[p.processing] += 1
                if p.processing != "unprocessed":
                    bucket["processed"] += 1
                    bucket["processed_with_jpg" if p.has_result_jpg else "processed_no_jpg"] += 1
                elif p.has_result_jpg:
                    bucket["unprocessed_with_jpg"] += 1
            elif p.pair_status == "jpg-only":
                bucket["jpg_only"] += 1
            elif p.pair_status == "orphan-sidecar":
                bucket["orphan_sidecars"] += 1
    return dict(sorted(out.items(), key=lambda kv: (kv[0] == "TOTAL", kv[0])))


def processing_by_directory(photos: list[Photo], dirs: list[str],
                            entries: list[FileEntry]) -> list[dict]:
    """One row per directory (direct contents only), including directories with no photos."""
    keys = ("jpg", "nef", "xmp", "pp3", "other", "unprocessed", "acr", "rt", "processed_with_jpg",
            "processed_no_jpg", "jpg_only", "orphan_sidecars", "bytes")
    rows = {d: dict.fromkeys(keys, 0) for d in dirs}
    for e in entries:
        if e.directory in rows:
            rows[e.directory][e.kind.value] += 1
            rows[e.directory]["bytes"] += e.size
    for p in photos:
        r = rows.get(p.directory)
        if r is None:
            continue
        if p.nef:
            if p.processing == "unprocessed":
                r["unprocessed"] += 1
            else:
                r["acr"] += p.processing in ("acr", "acr+rt")
                r["rt"] += p.processing in ("rt", "acr+rt")
                r["processed_with_jpg" if p.has_result_jpg else "processed_no_jpg"] += 1
        elif p.pair_status == "jpg-only":
            r["jpg_only"] += 1
        elif p.pair_status == "orphan-sidecar":
            r["orphan_sidecars"] += 1
    return [{"directory": d, **rows[d]} for d in sorted(rows)]


def photo_basename(p: Photo) -> str:
    return PurePosixPath(p.directory, p.stem).as_posix()
