"""Command line entry point: python -m photoanalyser --originals DIR --favourites DIR --out DIR"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .albums import analyse_albums
from .cache import Cache
from .config import Config
from .duplicates import find_duplicates
from .matching import Matcher
from .models import Kind
from .pairing import build_photos, processing_by_directory, processing_summary
from .pipeline import load_infos
from .progress import NULL, Reporter
from .report import write_report
from .report.builder import ReportData
from .scan import scan_tree
from .sequences import analyse_sequences


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def run(originals: Path, favourites: Path, out: Path, cache_path: Path | None, cfg: Config,
        log=print, reporter=NULL) -> ReportData:
    t0 = time.time()
    orig_scan = scan_tree(originals, "originals", cfg, reporter)
    fav_scan = scan_tree(favourites, "favourites", cfg, reporter)
    log(f"scanned {len(orig_scan.entries)} original and {len(fav_scan.entries)} favourite files")

    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = Cache(cache_path)
    try:
        entries = orig_scan.entries + fav_scan.entries
        infos = load_infos(entries, cfg, cache, reporter)
        log(f"hashed/read metadata ({cache.hits} cached, {cache.verified} re-verified by hash, "
            f"{cache.misses} computed) in {time.time() - t0:.1f}s")
        marks = {k: True for k in cache.marks()}
        if marks:
            log(f"{len(marks)} stage mark(s) loaded from the cache")
    finally:
        cache.close()

    orig_jpgs = [e for e in orig_scan.entries if e.kind is Kind.JPG]
    fav_jpgs = [e for e in fav_scan.entries if e.kind is Kind.JPG]

    photos = build_photos(orig_scan.entries, infos, cfg)
    processing = processing_summary(photos)
    dir_rows = processing_by_directory(photos, orig_scan.dirs, orig_scan.entries)

    capture_ts = {}
    for e in orig_scan.entries:
        i = infos.get(e.key)
        if i and i.meta and i.meta.ts is not None:
            capture_ts[(e.directory, e.stem.lower())] = i.meta.ts
    sequences = analyse_sequences(orig_scan.entries, cfg, capture_ts)

    results = Matcher(orig_jpgs, infos, cfg).match_all(fav_jpgs)
    albums = analyse_albums(results, orig_jpgs, cfg)
    dups = find_duplicates(fav_jpgs, infos, cfg)

    errors = orig_scan.errors + fav_scan.errors + [
        f"{k}: {i.error}" for k, i in infos.items() if i.error]
    data = ReportData(originals.resolve(), favourites.resolve(), orig_scan.entries, fav_scan.entries,
                      infos, photos, processing, dir_rows, results, albums, dups, sequences, errors, cfg=cfg, marks=marks)
    pages = write_report(data, out)
    log(f"wrote {len(pages)} pages to {out.resolve()} (open index.html) in {time.time() - t0:.1f}s")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="photoanalyser", description=__doc__)
    ap.add_argument("--originals", required=True, type=Path, help="root of the YYMM original archive")
    ap.add_argument("--favourites", required=True, type=Path, help="root of the favourites/galeries tree")
    ap.add_argument("--out", required=True, type=Path, help="directory for the HTML report")
    ap.add_argument("--config", type=Path, help="optional TOML file overriding thresholds")
    ap.add_argument("--cache", type=Path,
                    help="SQLite cache file (default: <out>/cache.sqlite; must be outside both trees)")
    ap.add_argument("--no-cache", action="store_true", help="do not read or write a cache")
    ap.add_argument("--quiet", action="store_true", help="no progress output on long steps")
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["serve"]:
        from .server import serve_main
        return serve_main(args[1:])
    a = ap.parse_args(args)

    for label, p in (("--originals", a.originals), ("--favourites", a.favourites)):
        if not p.is_dir():
            print(f"{label}: not a directory: {p}", file=sys.stderr)
            return 2
    cache_path = None if a.no_cache else (a.cache or a.out / "cache.sqlite")
    for root in (a.originals, a.favourites):
        for label, p in (("--out", a.out), ("--cache", cache_path)):
            if p is not None and _inside(p, root):
                print(f"refusing to run: {label} ({p}) is inside the analysed tree {root}; "
                      "the archives are treated as read-only", file=sys.stderr)
                return 2
    if _inside(a.originals, a.favourites) or _inside(a.favourites, a.originals):
        print("note: one tree is inside the other; files may be counted in both", file=sys.stderr)

    cfg = Config.from_toml(a.config) if a.config else Config()
    run(a.originals, a.favourites, a.out, cache_path, cfg, reporter=NULL if a.quiet else Reporter())
    return 0
