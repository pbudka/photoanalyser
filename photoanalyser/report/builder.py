"""Write the multi-page static HTML report (pure standard library, no network)."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .. import stages
from ..albums import AlbumReport
from ..config import Config
from ..duplicates import DuplicateGroup
from ..matching import Confidence, MatchResult
from ..models import FileEntry, FileInfo, Kind
from ..pairing import Photo
from ..sequences import SequenceGroup
from .assets import CSS, JS

PAGES = [("index.html", "Overview"), ("matches.html", "Matches"), ("albums.html", "Albums"),
         ("duplicates.html", "Duplicates"), ("sequences.html", "Sequences"),
         ("originals.html", "Originals")]

CONF_LABELS = {
    "exact": "Exact", "likely_visual": "Likely visual", "probable_metadata": "Probable (EXIF)",
    "ambiguous": "Ambiguous", "no_match": "No reliable match",
}


@dataclass
class ReportData:
    originals_root: Path
    favourites_root: Path
    original_entries: list[FileEntry]
    favourite_entries: list[FileEntry]
    infos: dict[str, FileInfo]
    photos: list[Photo]
    processing: dict[str, dict[str, int]]
    dir_rows: list[dict]
    results: list[MatchResult]
    albums: list[AlbumReport]
    duplicates: list[DuplicateGroup]
    sequences: list[SequenceGroup]
    errors: list[str]
    cfg: Config = field(default_factory=Config)
    marks: dict = field(default_factory=dict)


def _json(obj) -> str:
    # "</" must not appear inside the <script> block
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _page(active: str, title: str, subtitle: str, body: str, script: str) -> str:
    nav = "".join(f'<a href="{h}"{" class=on" if h == active else ""}>{html.escape(t)}</a>'
                  for h, t in PAGES)
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8>"
            f"<title>{html.escape(title)} - Photo archive analysis</title>"
            f"<style>{CSS}</style></head><body><nav>{nav}</nav><main>"
            f"<h1>{html.escape(title)}</h1><p class=sub>{subtitle}</p>{body}</main>"
            f"<script>{JS}</script><script>{script}</script></body></html>")


def _cards(items: list[tuple[str, object]]) -> str:
    return '<div class="cards">' + "".join(
        f'<div class="card"><b>{html.escape(str(v))}</b><span>{html.escape(k)}</span></div>'
        for k, v in items) + "</div>"


def _enc(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def _dir_filter(directory: str) -> str:
    """URL hash that sets the Originals page filters: Folder (top level), plus Directory when nested."""
    top = directory.split("/")[0]
    return f"top={_enc(top)}" + (f"&dir={_enc(directory)}" if "/" in directory else "")


def _has_files(r: dict) -> bool:
    return any(r[k] for k in ("jpg", "nef", "xmp", "pp3", "other"))


def _human(n: int) -> str:
    if n <= 0:
        return "0"
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024


def _fav_link(directory: str, n: int) -> str:
    """Count of favourites matched to this original directory, linking to Matches with its filters set."""
    if not n:
        return "0"
    top = directory.split("/")[0]
    return f'<a href="matches.html#otop={_enc(top)}&folder={_enc(directory)}">{n}</a>'


def _removed_link(directory: str, n: int) -> str:
    """Numbers missing from the filename sequences in this directory, linking to Sequences."""
    if not n:
        return "0"
    return f'<a href="sequences.html#dir={_enc(directory or "(root)")}">{n}</a>'


def _fmt_time(m) -> str:
    if not m or not m.captured:
        return ""
    return m.captured.strftime("%Y-%m-%d %H:%M:%S") + (f".{m.subsec}" if m.subsec else "")


def _cam(m) -> str:
    return (m.model or "") if m else ""


def write_report(d: ReportData, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []

    def emit(name: str, content: str) -> None:
        p = out / name
        p.write_text(content, encoding="utf-8")
        written.append(p)

    emit("index.html", _overview(d))
    emit("matches.html", _matches(d))
    emit("albums.html", _albums(d))
    emit("duplicates.html", _duplicates(d))
    emit("sequences.html", _sequences(d))
    emit("originals.html", _originals(d))
    return written


# ------------------------------------------------------------------ overview
def _overview(d: ReportData) -> str:
    cnt = lambda es, k: sum(1 for e in es if e.kind is k)  # noqa: E731
    o, f = d.original_entries, d.favourite_entries
    conf = {c.value: 0 for c in Confidence}
    for r in d.results:
        conf[r.confidence.value] += 1
    tot = d.processing.get("TOTAL", {})

    body = "<h2>Archive contents</h2>" + _cards([
        ("original JPG", cnt(o, Kind.JPG)), ("original NEF", cnt(o, Kind.NEF)),
        ("XMP sidecars (ACR)", cnt(o, Kind.XMP)), ("PP3 sidecars (RawTherapee)", cnt(o, Kind.PP3)),
        ("other files in originals", cnt(o, Kind.OTHER)),
        ("favourite JPG", cnt(f, Kind.JPG)), ("albums", len({e.directory for e in f if e.kind is Kind.JPG}))])

    body += "<h2>Matching of favourites</h2>" + _cards(
        [(CONF_LABELS[k], v) for k, v in conf.items()]) + \
        '<p class=small>Click a result type on the <a href="matches.html">Matches</a> page to filter. ' \
        "Ambiguous and unmatched favourites need manual review.</p>"

    gaps = sum(1 for s in d.sequences if s.gaps)
    roll = sum(1 for s in d.sequences if s.rollover)
    body += "<h2>Other findings</h2>" + _cards([
        ("duplicate groups (exact)", sum(1 for g in d.duplicates if g.kind == "exact")),
        ("duplicate groups (visual)", sum(1 for g in d.duplicates if g.kind == "visual")),
        ("sequences with gaps", gaps), ("counter rollovers", roll)])
    body += ('<p class=small><a href="duplicates.html">Duplicates</a> &middot; '
             '<a href="sequences.html">Sequences</a> &middot; <a href="albums.html">Albums</a></p>')

    body += "<h2>RAW processing status</h2>" + _cards([
        ("NEF files", tot.get("nef", 0)), ("not processed", tot.get("unprocessed", 0)),
        ("processed (XMP/PP3)", tot.get("processed", 0)),
        ("processed + JPG result", tot.get("processed_with_jpg", 0)),
        ("processed, no JPG found", tot.get("processed_no_jpg", 0)),
        ("JPG without NEF", tot.get("jpg_only", 0)),
        ("orphan sidecars", tot.get("orphan_sidecars", 0))])
    body += ("<p class=small>Sidecars are not parsed: an <b>XMP</b> means the NEF was processed in Adobe "
             "Camera Raw, a <b>PP3</b> in RawTherapee. A JPG next to a processed NEF means the "
             "processing produced a result.</p>")
    body += (f"<h2>Original directories with files ({sum(1 for r in d.dir_rows if r['directory'] and _has_files(r))})</h2>"
             "<p class=small>Every directory under the originals root that has files directly in it, nested ones included, "
             "with the counts for those files (not its subdirectories). Directories with no files are not listed. "
             "Directory names link to their photos. The four tick columns show how far each folder is through "
             "<b>prune &rarr; process &rarr; generate &rarr; select</b> (empty = not started, grey = partly, "
             "green = largely done, by the thresholds in the tooltip). Click a tick to mark that stage complete "
             "yourself (solid green); click again to undo. Ticks are saved in the report's "
             "<span class=mono>cache.sqlite</span>, so they survive re-analysis and show in any browser, but only "
             "while the report is opened through <span class=mono>python -m photoanalyser serve --out "
             "&lt;report folder&gt;</span>; a page opened straight from the file is read-only.</p>"
             "<div id=proc></div>")

    if d.errors:
        body += (f'<h2>Scan problems ({len(d.errors)})</h2><div class=note><details><summary>show</summary>'
                 + "".join(f"<div class='mono'>{html.escape(e)}</div>" for e in d.errors[:500])
                 + "</details></div>")

    fav_counts: dict[str, int] = {}
    for m in d.results:
        if m.original is not None:
            fav_counts[m.original.directory] = fav_counts.get(m.original.directory, 0) + 1
    removed: dict[str, int] = {}
    for s in d.sequences:
        removed[s.directory] = removed.get(s.directory, 0) + s.missing_total
    kept: dict[str, int] = {}
    for s in d.sequences:
        kept[s.directory] = kept.get(s.directory, 0) + s.count
    rows = []
    for r in d.dir_rows:
        if not r["directory"] or not _has_files(r):
            continue  # the archive root, and directories with no files directly in them, are not listed
        name = r["directory"]
        top = name.split("/")[0]
        n_rem, n_fav = removed.get(name, 0), fav_counts.get(name, 0)
        sidecar = r["processed_with_jpg"] + r["processed_no_jpg"]
        rows.append({
            "mkey": name,
            "dir": f'<a href="originals.html#{_dir_filter(name)}">{html.escape(name)}</a>',
            "year": f"20{top[:2]}" if re.fullmatch(r"\d{4}", top) else "",
            "top": top,
            "pruned": stages.pruned(n_rem, kept.get(name, 0), d.cfg),
            "processed": stages.processed(r["nef"], sidecar, d.cfg),
            "generated": stages.generated(sidecar, r["processed_with_jpg"], d.cfg),
            "selected": stages.selected(n_fav, r["jpg"], d.cfg),
            "favs_n": n_fav, "favs": _fav_link(name, n_fav),
            "removed_n": n_rem, "removed": _removed_link(name, n_rem),
            "jpg": r["jpg"], "nef": r["nef"], "xmp": r["xmp"], "pp3": r["pp3"], "other": r["other"],
            "jpgonly": r["jpg_only"], "size_n": r["bytes"], "size": _human(r["bytes"])})
    cols = [
        {"key": "dir", "label": "Directory", "type": "html"},
        {"key": "year", "label": "Year", "filter": 1},
        {"key": "top", "label": "Top folder", "filter": 1},
        {"key": "pruned", "label": "Pruned", "type": "tick"},
        {"key": "processed", "label": "Processed", "type": "tick"},
        {"key": "generated", "label": "Generated", "type": "tick"},
        {"key": "selected", "label": "Selected \u2713", "type": "tick"},
        {"key": "size", "label": "Size", "num": 1, "sortKey": "size_n"},
        {"key": "nef", "label": "NEF", "num": 1},
        {"key": "removed", "label": "Removed", "num": 1, "type": "html", "sortKey": "removed_n"},
        {"key": "xmp", "label": "XMP", "num": 1},
        {"key": "pp3", "label": "PP3", "num": 1},
        {"key": "jpg", "label": "JPG", "num": 1},
        {"key": "favs", "label": "Selected", "num": 1, "type": "html", "sortKey": "favs_n"},
        {"key": "jpgonly", "label": "JPG only", "num": 1},
        {"key": "other", "label": "Other", "num": 1}]
    script = (f"makeTable(document.getElementById('proc'),{{columns:{_json(cols)},rows:{_json(rows)},"
              f"marks:{_json(d.marks)}}});")
    sub = (f"Originals: <span class=mono>{html.escape(str(d.originals_root))}</span> &middot; "
           f"Favourites: <span class=mono>{html.escape(str(d.favourites_root))}</span> &middot; "
           f"generated {datetime.now():%Y-%m-%d %H:%M}. Read-only analysis; no files were modified.")
    return _page("index.html", "Overview", sub, body, script)


# ------------------------------------------------------------------- matches
def _matches(d: ReportData) -> str:
    rows = []
    for r in d.results:
        fi = d.infos.get(r.favourite.key)
        row = {
            "conf": r.confidence.value, "album": r.favourite.directory or "(root)",
            "fav": r.favourite.name,
            "orig": r.original.rel if r.original else "",
            "folder": (r.original.directory if r.original else ""),
            "otop": (r.original.directory.split("/")[0] if r.original and r.original.directory else ""),
            "evidence": r.evidence,
            "cands": [c.describe() for c in r.candidates] if (not r.original or len(r.candidates) > 1) else [],
            "cam": _cam(fi.meta if fi else None), "taken": _fmt_time(fi.meta if fi else None),
            "size": f"{(fi.meta.width or 0)}x{(fi.meta.height or 0)}" if fi and fi.meta else "",
        }
        rows.append(row)
    cols = [
        {"key": "conf", "label": "Result", "type": "badge", "filter": 1, "labels": CONF_LABELS},
        {"key": "album", "label": "Album", "filter": 1}, {"key": "fav", "label": "Favourite"},
        {"key": "orig", "label": "Matched original"},
        {"key": "otop", "label": "Original top folder", "filter": 1},
        {"key": "folder", "label": "Original folder", "filter": 1},
        {"key": "evidence", "label": "Evidence", "type": "list"},
        {"key": "cands", "label": "Candidates for review", "type": "more"},
        {"key": "cam", "label": "Camera"}, {"key": "taken", "label": "Captured (EXIF)"},
        {"key": "size", "label": "Pixels"}]
    sub = ("Each favourite and the original it was matched to. Matching never relies on filenames or "
           "filesystem dates; uncertain results list all candidates instead of choosing silently. "
           "Filters can be combined; columns sort on click.")
    return _page("matches.html", "Matches", sub, '<div id=t></div>',
                 f"makeTable(document.getElementById('t'),{{columns:{_json(cols)},rows:{_json(rows)}}});")


# -------------------------------------------------------------------- albums
def _albums(d: ReportData) -> str:
    rows = []
    for a in d.albums:
        rows.append({
            "album": a.album, "total": a.total,
            "exact": a.counts["exact"], "visual": a.counts["likely_visual"],
            "probable": a.counts["probable_metadata"], "ambiguous": a.counts["ambiguous"],
            "none": a.counts["no_match"], "verdict": a.verdict,
            "folders": [f"{l.folder}: {l.matched} matched ({l.share:.0%} of album), "
                        f"{l.coverage:.0%} of that folder's {l.folder_jpgs} JPG(s)"
                        + (f", {l.exact} exact" if l.exact else "") for l in a.links],
            "evidence": a.evidence,
        })
    cols = [
        {"key": "album", "label": "Favourite album"},
        {"key": "total", "label": "Photos", "num": 1},
        {"key": "exact", "label": "Exact", "num": 1}, {"key": "visual", "label": "Likely visual", "num": 1},
        {"key": "probable", "label": "Probable", "num": 1},
        {"key": "ambiguous", "label": "Ambiguous", "num": 1}, {"key": "none", "label": "Unmatched", "num": 1},
        {"key": "verdict", "label": "Correspondence", "filter": 1},
        {"key": "folders", "label": "Original folders (matched photos)", "type": "list"},
        {"key": "evidence", "label": "Evidence"}]
    script = (f"const cols={_json(cols)};cols[0]={{key:'album',label:'Favourite album',type:'html'}};"
              f"const rows={_json(rows)};rows.forEach(r=>{{const e=encodeURIComponent(r.album);"
              f"r.album=`<a href=\"matches.html#album=${{e}}\">${{r.album.replace(/&/g,'&amp;').replace(/</g,'&lt;')}}</a>`}});"
              f"makeTable(document.getElementById('t'),{{columns:cols,rows}});")
    sub = ("Which original folders each favourites album draws from, derived only from favourites that "
           "were matched with confidence. A folder-to-album relation is reported where the evidence "
           "supports it, never forced. Album names link to their matches.")
    return _page("albums.html", "Albums", sub, '<div id=t></div>', script)


# ---------------------------------------------------------------- duplicates
def _duplicates(d: ReportData) -> str:
    rows = [{"kind": g.kind, "scope": g.scope, "n": len(g.members),
             "locs": [m.rel for m in g.members], "note": g.note} for g in d.duplicates]
    cols = [
        {"key": "kind", "label": "Type", "type": "badge", "filter": 1,
         "labels": {"exact": "Exact duplicate", "visual": "Visually similar"}},
        {"key": "scope", "label": "Scope", "filter": 1}, {"key": "n", "label": "Files", "num": 1},
        {"key": "locs", "label": "Locations (favourites)", "type": "list"}, {"key": "note", "label": "Note"}]
    body = ("" if rows else '<div class=note>No duplicates found among the favourites.</div>') + '<div id=t></div>'
    sub = ("Exact duplicates are byte-identical. Visually similar files are only candidates: they may be "
           "resized copies, edits or neighbouring frames of a burst.")
    return _page("duplicates.html", "Duplicates", sub, body,
                 f"makeTable(document.getElementById('t'),{{columns:{_json(cols)},rows:{_json(rows)}}});")


# ----------------------------------------------------------------- sequences
def _sequences(d: ReportData) -> str:
    rows = []
    for s in d.sequences:
        gap_txt = [f"{s.fmt(g.after)} \u2192 {s.fmt(g.before)}: "
                   + (f"{g.missing} missing" if g.kind == "gap" else f"jump of {g.missing} (not counted as missing)")
                   for g in s.gaps]
        ro = ""
        if s.rollover:
            r = s.rollover
            ro = (f"counter wrapped after {s.fmt(r['from'])}, restarting at {s.fmt(r['to'])}"
                  + (" (confirmed by EXIF order)" if r["confirmed_by_exif"] else " (inferred from numbers)")
                  + f"; {r['missing_across_wrap']} number(s) unused around the wrap")
        status = "no gaps" if s.contiguous else ("gaps" if s.missing_total else "jumps only")
        rows.append({"dir": s.directory or "(root)", "prefix": s.prefix or "(none)", "count": s.count,
                     "range": f"{s.fmt(s.first)} \u2013 {s.fmt(s.last)}", "status": status,
                     "missing": s.missing_total, "gaps": gap_txt, "rollover": ro})
    cols = [
        {"key": "dir", "label": "Original directory", "filter": 1},
        {"key": "prefix", "label": "Prefix", "filter": 1}, {"key": "count", "label": "Photos", "num": 1},
        {"key": "range", "label": "Range (chronological)"},
        {"key": "status", "label": "Status", "filter": 1},
        {"key": "missing", "label": "Removed", "num": 1},
        {"key": "gaps", "label": "Gaps", "type": "more"}, {"key": "rollover", "label": "Counter rollover"}]
    sub = ("Filename counters of the NEF files, examined per directory and prefix (JPGs are ignored). A sequence with no gaps is likely "
           "unpruned, but this is an indication, not proof. A wrap such as 9999 \u2192 0001 is detected "
           "and reported separately, never as thousands of missing photos.")
    return _page("sequences.html", "Sequences", sub, '<div id=t></div>',
                 f"makeTable(document.getElementById('t'),{{columns:{_json(cols)},rows:{_json(rows)}}});")


# ----------------------------------------------------------------- originals
def _originals(d: ReportData) -> str:
    rows = []
    state_label = {"unprocessed": "not processed", "acr": "ACR (XMP)", "rt": "RawTherapee (PP3)",
                   "acr+rt": "ACR + RawTherapee"}
    for p in d.photos:
        if p.nef:
            proc = state_label[p.processing]
            result = "JPG produced" if p.jpgs else ("none found" if p.processing != "unprocessed" else "")
        else:
            proc = ""
            result = ""
        meta = d.infos.get(p.nef.key).meta if p.nef and d.infos.get(p.nef.key) else None
        if not meta and p.jpgs and d.infos.get(p.jpgs[0].key):
            meta = d.infos[p.jpgs[0].key].meta
        rows.append({
            "top": p.top_folder, "dir": p.directory or "(root)", "name": p.stem,
            "files": ", ".join(sorted(x for x in (
                "NEF" if p.nef else "", f"JPG\u00d7{len(p.jpgs)}" if len(p.jpgs) > 1 else ("JPG" if p.jpgs else ""),
                "XMP" if p.xmps else "", "PP3" if p.pp3s else "") if x)),
            "status": p.pair_status, "proc": proc, "result": result,
            "taken": _fmt_time(meta), "cam": _cam(meta), "notes": p.notes})
    cols = [
        {"key": "top", "label": "Folder", "filter": 1}, {"key": "dir", "label": "Directory", "filter": 1},
        {"key": "name", "label": "Name"}, {"key": "files", "label": "Files", "filter": 1},
        {"key": "status", "label": "NEF/JPG relation", "filter": 1},
        {"key": "proc", "label": "RAW processing", "filter": 1},
        {"key": "result", "label": "Result", "filter": 1},
        {"key": "taken", "label": "Captured (EXIF)"}, {"key": "cam", "label": "Camera"},
        {"key": "notes", "label": "Notes", "type": "list"}]
    sub = ("Logical photos in the original archive: NEF, JPG and sidecar files grouped by directory and name. "
           "A NEF and JPG with the same name are only treated as a pair when EXIF does not contradict it "
           "(<b>confirmed</b> = EXIF agrees, <b>name-only</b> = no EXIF to check).")
    return _page("originals.html", "Originals", sub, '<div id=t></div>',
                 f"makeTable(document.getElementById('t'),{{columns:{_json(cols)},rows:{_json(rows)}}});")
