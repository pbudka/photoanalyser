"""Load per-file facts (hashes, EXIF) with caching. Read-only on the analysed trees."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .cache import Cache
from .config import Config
from .hashing import perceptual_hashes, sha256_file
from .metadata import read_meta
from .models import FileEntry, FileInfo, Kind, PhotoMeta
from .progress import NULL, fmt_secs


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


# The cache is written to disk as the run proceeds (not only at the end), so an interrupted or killed
# run keeps everything it finished and the next run resumes from there.
COMMIT_EVERY_N = 100
COMMIT_EVERY_S = 2.0
PARALLEL_SPEEDUP = 2.5   # measured gain of the thread pool on the sample archive; only used for the estimate


class _Saver:
    def __init__(self, cache: Cache):
        self.cache = cache
        self.pending = 0
        self.last = time.monotonic()

    def put(self, e: FileEntry, info: FileInfo) -> None:
        self.cache.put(e.key, e.size, e.mtime, info)
        self.pending += 1
        if self.pending >= COMMIT_EVERY_N or time.monotonic() - self.last >= COMMIT_EVERY_S:
            self.flush()

    def flush(self) -> None:
        if self.pending:
            self.cache.commit()
        self.pending = 0
        self.last = time.monotonic()


def _cost(e: FileEntry, cfg: Config) -> float:
    """Estimated single-thread seconds for one file."""
    if e.kind is Kind.JPG:
        return e.size / 1e6 / cfg.cost_jpg_mb_per_s
    return cfg.cost_nef_ms / 1000


def _resolve(e: FileEntry, cache: Cache, saver: _Saver) -> FileInfo | None:
    """Cached info for this file, or None when it has to be computed."""
    hit = cache.get(e.key, e.size, e.mtime)
    if hit is not None:
        cache.hits += 1
        return hit
    old = cache.get_same_size(e.key, e.size) if e.kind is Kind.JPG else None
    if old is not None and old.sha256 and _same_content(e, old.sha256):
        # only the mtime changed (copied/touched): content is identical, keep the costly hashes
        cache.verified += 1
        saver.put(e, old)
        return old
    cache.misses += 1
    return None


def load_infos(entries: list[FileEntry], cfg: Config, cache: Cache, reporter=NULL) -> dict[str, FileInfo]:
    """Return {entry.key: FileInfo} for every entry that needs one (JPG, and NEF EXIF)."""
    wanted = [e for e in entries
              if e.kind is Kind.JPG or (e.kind is Kind.NEF and cfg.read_nef_exif)]
    infos: dict[str, FileInfo] = {}
    todo: list[FileEntry] = []
    saver = _Saver(cache)
    try:
        with reporter.task("checking cache", len(wanted)) as checking:
            for e in wanted:
                info = _resolve(e, cache, saver)
                if info is None:
                    todo.append(e)
                else:
                    infos[e.key] = info
                checking.tick()

        if todo:
            total_cost = sum(_cost(e, cfg) for e in todo)
            est = total_cost / max(1.0, min(float(cfg.workers), PARALLEL_SPEEDUP))
            if est >= 3:
                nef = sum(1 for e in todo if e.kind is Kind.NEF)
                jpg = [e for e in todo if e.kind is Kind.JPG]
                reporter.say(f"to process: {nef} NEF + {len(jpg)} JPG ({sum(e.size for e in jpg) / 1e6:,.0f} MB of JPG); "
                             f"estimated about {fmt_secs(est)} (refined as it runs)")
            pool = ThreadPoolExecutor(max_workers=max(1, cfg.workers))
            try:
                with reporter.task("hashing and reading EXIF", len(todo), weight=total_cost) as working:
                    futures = {pool.submit(_compute, e, cfg): e for e in todo}
                    for fut in as_completed(futures):
                        e = futures[fut]
                        info = fut.result()
                        infos[e.key] = info
                        saver.put(e, info)
                        working.tick(weight=_cost(e, cfg))
            finally:
                pool.shutdown(wait=False, cancel_futures=True)   # on Ctrl+C do not wait for the queue
    finally:
        saver.flush()                                            # keep everything finished so far
    return {e.key: infos[e.key] for e in wanted}                 # deterministic order
