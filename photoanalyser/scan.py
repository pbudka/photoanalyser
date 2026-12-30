"""Read-only recursive directory scan. Only lists files and reads their size/mtime."""
from __future__ import annotations

import os
from pathlib import Path

from .config import Config
from .models import FileEntry, Kind, ScanResult
from .progress import NULL


def classify(name: str, cfg: Config) -> Kind:
    ext = os.path.splitext(name)[1].lower()
    if ext in cfg.nef_exts:
        return Kind.NEF
    if ext in cfg.jpg_exts:
        return Kind.JPG
    if ext in cfg.xmp_exts:
        return Kind.XMP
    if ext in cfg.pp3_exts:
        return Kind.PP3
    return Kind.OTHER


def scan_tree(root: Path, label: str, cfg: Config, reporter=NULL) -> ScanResult:
    result = ScanResult()
    root = root.resolve()
    task = reporter.task(f"scanning {label}")  # total unknown until the walk ends

    def onerror(e: OSError) -> None:
        result.errors.append(f"{e.filename}: {e.strerror}")

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames.sort()
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        result.dirs.append("" if rel_dir == "." else rel_dir)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            task.tick()
            try:
                st = p.stat()
            except OSError as e:
                result.errors.append(f"{p}: {e.strerror}")
                continue
            rel = p.relative_to(root).as_posix()
            result.entries.append(
                FileEntry(label, rel, p, classify(name, cfg), st.st_size, st.st_mtime))
    task.finish()
    return result
