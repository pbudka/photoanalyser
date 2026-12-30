"""Load per-file facts (hashes, EXIF) with caching. Read-only on the analysed trees."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .cache import Cache
from .config import Config
from .hashing import perceptual_hashes, sha256_file
from .metadata import read_meta
from .models import FileEntry, FileInfo, Kind, PhotoMeta


def _compute(e: FileEntry, cfg: Config) -> FileInfo:
    info = FileInfo()
    if e.kind is Kind.JPG:
        try:
            info.sha256 = sha256_file(e.abs_path)
        except OSError as ex:
            info.error = f"hash: {ex}"
            return info
        try:
            info.dhash, info.phash, (w, h) = perceptual_hashes(e.abs_path)
        except Exception as ex:  # corrupt/unsupported image
            info.error = f"image: {ex}"
            w = h = None
        try:
            info.meta = read_meta(e.abs_path)
        except Exception as ex:
            info.error = (info.error + "; " if info.error else "") + f"exif: {ex}"
        if info.meta is None:
            info.meta = PhotoMeta()
        info.meta.width = info.meta.width or w
        info.meta.height = info.meta.height or h
    elif e.kind is Kind.NEF and cfg.read_nef_exif:
        try:
            info.meta = read_meta(e.abs_path)
        except Exception as ex:
            info.error = f"exif: {ex}"
    return info


def _same_content(e: FileEntry, sha256: str) -> bool:
    try:
        return sha256_file(e.abs_path) == sha256
    except OSError:
        return False


def load_infos(entries: list[FileEntry], cfg: Config, cache: Cache) -> dict[str, FileInfo]:
    """Return {entry.key: FileInfo} for every entry that needs one (JPG, and NEF EXIF)."""
    wanted = [e for e in entries
              if e.kind is Kind.JPG or (e.kind is Kind.NEF and cfg.read_nef_exif)]
    infos: dict[str, FileInfo] = {}
    todo: list[FileEntry] = []
    for e in wanted:
        hit = cache.get(e.key, e.size, e.mtime)
        if hit is not None:
            cache.hits += 1
            infos[e.key] = hit
            continue
        old = cache.get_same_size(e.key, e.size) if e.kind is Kind.JPG else None
        if old is not None and old.sha256 and _same_content(e, old.sha256):
            # only the mtime changed (copied/touched): content is identical, keep the costly hashes
            cache.verified += 1
            infos[e.key] = old
            cache.put(e.key, e.size, e.mtime, old)
            continue
        cache.misses += 1
        todo.append(e)

    with ThreadPoolExecutor(max_workers=max(1, cfg.workers)) as pool:
        for e, info in zip(todo, pool.map(lambda x: _compute(x, cfg), todo)):
            infos[e.key] = info
            cache.put(e.key, e.size, e.mtime, info)
    cache.commit()
    return infos
