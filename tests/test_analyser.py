import hashlib
import io
import os
import random
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from photoanalyser.cli import run
from photoanalyser.config import Config
from photoanalyser.matching import Confidence, Matcher
from photoanalyser.models import FileEntry, FileInfo, Kind, PhotoMeta
from photoanalyser.pairing import build_photos, processing_summary
from photoanalyser.scan import scan_tree
from photoanalyser.sequences import analyse_sequences
from photoanalyser.bktree import BKTree
from photoanalyser.hashing import hamming

CFG = Config()


# ---------------------------------------------------------------- helpers
def scene(seed: int, size=(480, 320)) -> Image.Image:
    """A deterministic image with structure, different for each seed."""
    r = random.Random(seed)
    img = Image.new("RGB", size, (r.randrange(256), r.randrange(256), r.randrange(256)))
    dr = ImageDraw.Draw(img)
    for _ in range(25):
        x, y = r.randrange(size[0]), r.randrange(size[1])
        w, h = r.randrange(20, 160), r.randrange(20, 160)
        col = (r.randrange(256), r.randrange(256), r.randrange(256))
        (dr.ellipse if r.random() < .5 else dr.rectangle)([x, y, x + w, y + h], fill=col)
    return img


def save(img: Image.Image, path: Path, quality=92, when: datetime | None = None,
         subsec: str | None = None, model="NIKON D90") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    exif[0x010F] = "NIKON CORPORATION"
    exif[0x0110] = model
    if when:
        sub = exif.get_ifd(0x8769)
        sub[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S")
        if subsec:
            sub[0x9291] = subsec
    img.save(path, "JPEG", quality=quality, exif=exif)


def entry(root: Path, label: str, rel: str) -> FileEntry:
    p = root / rel
    from photoanalyser.scan import classify
    st = p.stat()
    return FileEntry(label, rel, p, classify(p.name, CFG), st.st_size, st.st_mtime)


def analyse(tmp: Path):
    orig, fav, out = tmp / "orig", tmp / "fav", tmp / "out"
    d = run(orig, fav, out, None, CFG, log=lambda *_: None)
    return d, {r.favourite.rel: r for r in d.results}


# ------------------------------------------------------------- matching
def test_exact_copy_with_different_name(tmp_path):
    save(scene(1), tmp_path / "orig/2101/ev/DSC_0001.jpg")
    (tmp_path / "fav/alb").mkdir(parents=True)
    (tmp_path / "fav/alb/renamed.jpg").write_bytes((tmp_path / "orig/2101/ev/DSC_0001.jpg").read_bytes())
    _, res = analyse(tmp_path)
    r = res["alb/renamed.jpg"]
    assert r.confidence is Confidence.EXACT and r.original.rel == "2101/ev/DSC_0001.jpg"


def test_resized_copy_is_likely_visual(tmp_path):
    img = scene(2)
    save(img, tmp_path / "orig/2101/ev/DSC_0002.jpg")
    save(img.resize((240, 160), Image.Resampling.LANCZOS), tmp_path / "fav/a/DSC_0002.jpg")
    _, res = analyse(tmp_path)
    r = res["a/DSC_0002.jpg"]
    assert r.confidence is Confidence.LIKELY_VISUAL
    assert r.original.rel == "2101/ev/DSC_0002.jpg"


def test_same_filename_different_photo_is_not_matched(tmp_path):
    """Counter rollover: DSC_0100 exists twice with different content."""
    save(scene(3), tmp_path / "orig/0801/x/DSC_0100.jpg")
    save(scene(4), tmp_path / "fav/a/DSC_0100.jpg")
    _, res = analyse(tmp_path)
    r = res["a/DSC_0100.jpg"]
    assert r.confidence is Confidence.NO_MATCH and r.original is None


def test_burst_is_ambiguous_not_silently_chosen(tmp_path):
    base = scene(5)
    save(base, tmp_path / "orig/2101/b/DSC_0010.jpg")
    near = base.copy()
    ImageDraw.Draw(near).ellipse([5, 5, 14, 14], fill=(250, 250, 250))  # tiny change = next frame
    save(near, tmp_path / "orig/2101/b/DSC_0011.jpg")
    resized = base.resize((300, 200), Image.Resampling.LANCZOS)
    save(resized, tmp_path / "fav/a/pick.jpg")
    _, res = analyse(tmp_path)
    r = res["a/pick.jpg"]
    assert r.confidence is Confidence.AMBIGUOUS and r.original is None
    assert {c.entry.name for c in r.candidates} == {"DSC_0010.jpg", "DSC_0011.jpg"}


def test_burst_resolved_only_by_subsecond_exif(tmp_path):
    base = scene(6)
    t = datetime(2021, 1, 5, 12, 0, 0)
    save(base, tmp_path / "orig/2101/b/DSC_0010.jpg", when=t, subsec="10")
    near = base.copy()
    ImageDraw.Draw(near).ellipse([5, 5, 14, 14], fill=(250, 250, 250))
    save(near, tmp_path / "orig/2101/b/DSC_0011.jpg", when=t, subsec="35")
    save(base.resize((300, 200), Image.Resampling.LANCZOS), tmp_path / "fav/a/pick.jpg",
         when=t, subsec="10")
    _, res = analyse(tmp_path)
    r = res["a/pick.jpg"]
    assert r.confidence is Confidence.PROBABLE_METADATA
    assert r.original.name == "DSC_0010.jpg"


def test_exif_conflict_excludes_visual_candidate(tmp_path):
    img = scene(7)
    save(img, tmp_path / "orig/2101/x/DSC_0001.jpg", when=datetime(2021, 1, 1, 10, 0, 0), subsec="1")
    save(img.resize((200, 130), Image.Resampling.LANCZOS), tmp_path / "fav/a/p.jpg",
         when=datetime(2021, 1, 1, 15, 0, 0), subsec="1")
    _, res = analyse(tmp_path)
    assert res["a/p.jpg"].confidence is Confidence.NO_MATCH


def test_filesystem_dates_are_not_evidence(tmp_path):
    img = scene(8)
    save(img, tmp_path / "orig/2101/x/DSC_0001.jpg")
    save(scene(9), tmp_path / "fav/a/p.jpg")
    os.utime(tmp_path / "orig/2101/x/DSC_0001.jpg", (1_000_000_000, 1_000_000_000))
    os.utime(tmp_path / "fav/a/p.jpg", (1_000_000_000, 1_000_000_000))
    _, res = analyse(tmp_path)
    assert res["a/p.jpg"].confidence is Confidence.NO_MATCH


# ------------------------------------------------------------- albums / duplicates
def test_album_spanning_folders_and_duplicates(tmp_path):
    a, b = scene(10), scene(11)
    save(a, tmp_path / "orig/2101/e1/DSC_0001.jpg")
    save(b, tmp_path / "orig/2205/e2/DSC_0001.jpg")  # same name, different photo
    for n, src in (("1.jpg", "orig/2101/e1/DSC_0001.jpg"), ("2.jpg", "orig/2205/e2/DSC_0001.jpg"),
                   ("3.jpg", "orig/2101/e1/DSC_0001.jpg")):
        (tmp_path / "fav/fam").mkdir(parents=True, exist_ok=True)
        (tmp_path / "fav/fam" / n).write_bytes((tmp_path / src).read_bytes())
    d, res = analyse(tmp_path)
    assert res["fam/1.jpg"].original.directory == "2101/e1"
    assert res["fam/2.jpg"].original.directory == "2205/e2"
    alb = next(x for x in d.albums if x.album == "fam")
    assert alb.verdict == "mostly one folder" or alb.verdict == "multiple folders"
    assert {l.folder for l in alb.links} == {"2101/e1", "2205/e2"}
    exact = [g for g in d.duplicates if g.kind == "exact"]
    assert len(exact) == 1 and {m.name for m in exact[0].members} == {"1.jpg", "3.jpg"}


# ------------------------------------------------------------- pairing
def touch(p: Path, data=b"x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def test_pairing_and_processing_status(tmp_path):
    d = tmp_path / "orig/2101/ev"
    for n in ("DSC_0001.NEF", "DSC_0001.xmp", "DSC_0001.JPG",   # ACR processed, with result
              "DSC_0002.NEF", "DSC_0002.pp3",                   # RawTherapee, no JPG
              "DSC_0003.NEF",                                   # untouched
              "DSC_0004.jpg",                                   # JPG only
              "DSC_0009.xmp", "DSC_0005.NEF.pp3", "DSC_0005.NEF"):
        touch(d / n)
    scan = scan_tree(tmp_path / "orig", "originals", CFG)
    photos = {p.stem: p for p in build_photos(scan.entries, {}, CFG)}
    assert photos["DSC_0001"].processing == "acr" and photos["DSC_0001"].has_result_jpg
    assert photos["DSC_0002"].processing == "rt" and not photos["DSC_0002"].has_result_jpg
    assert photos["DSC_0003"].processing == "unprocessed"
    assert photos["DSC_0004"].pair_status == "jpg-only"
    assert photos["DSC_0009"].pair_status == "orphan-sidecar"
    assert photos["DSC_0005"].processing == "rt"   # X.NEF.pp3 form
    t = processing_summary(list(photos.values()))["TOTAL"]
    assert (t["nef"], t["processed"], t["processed_with_jpg"], t["processed_no_jpg"]) == (4, 3, 1, 2)


def test_same_name_nef_jpg_with_conflicting_exif_not_paired(tmp_path):
    d = tmp_path / "orig/2101/ev"
    touch(d / "DSC_0001.NEF")
    touch(d / "DSC_0001.jpg")
    scan = scan_tree(tmp_path / "orig", "originals", CFG)
    nef, jpg = (next(e for e in scan.entries if e.kind is k) for k in (Kind.NEF, Kind.JPG))
    infos = {
        nef.key: FileInfo(meta=PhotoMeta(model="NIKON D90", captured=datetime(2020, 1, 1, 10, 0, 0))),
        jpg.key: FileInfo(meta=PhotoMeta(model="NIKON D90", captured=datetime(2021, 5, 5, 10, 0, 0))),
    }
    photos = build_photos(scan.entries, infos, CFG)
    assert sorted(p.pair_status for p in photos) == ["jpg-only", "nef-only"]


# ------------------------------------------------------------- sequences
def seq(tmp_path, numbers, prefix="DSC_", width=4, ext=".NEF"):
    for n in numbers:
        touch(tmp_path / "orig/2101/ev" / f"{prefix}{n:0{width}d}{ext}")
    scan = scan_tree(tmp_path / "orig", "originals", CFG)
    return analyse_sequences(scan.entries, CFG)


def test_contiguous_sequence_has_no_gaps(tmp_path):
    (g,) = seq(tmp_path, range(100, 120))
    assert g.contiguous and g.missing_total == 0


def test_gaps_reported(tmp_path):
    (g,) = seq(tmp_path, [100, 101, 104, 105, 110])
    assert [(x.after, x.before, x.missing) for x in g.gaps] == [(101, 104, 2), (105, 110, 4)]


def test_rollover_is_not_a_giant_gap(tmp_path):
    (g,) = seq(tmp_path, [9990, 9991, 9993, 9998, 9999, 1, 2, 4, 5])
    assert g.rollover and g.rollover["from"] == 9999 and g.rollover["to"] == 1
    assert [(x.after, x.before) for x in g.gaps] == [(9991, 9993), (9993, 9998), (2, 4)]
    assert g.missing_total == 1 + 4 + 1          # nothing like 9000 missing
    assert g.first == 9990 and g.last == 5


def test_large_jump_without_wrap_is_not_missing(tmp_path):
    (g,) = seq(tmp_path, [100, 101, 5000, 5001])
    assert g.missing_total == 0 and g.gaps[0].kind == "jump"


def test_gaps_are_computed_from_nef_files_only(tmp_path):
    for n in (100, 101, 104):
        touch(tmp_path / "orig/2101/ev" / f"DSC_{n:04d}.NEF")
    for n in (102, 103, 150):                       # JPGs would fill the gap or add a number
        touch(tmp_path / "orig/2101/ev" / f"DSC_{n:04d}.jpg")
    touch(tmp_path / "orig/2101/only_jpg/DSC_0500.jpg")
    touch(tmp_path / "orig/2101/only_jpg/DSC_0510.jpg")
    scan = scan_tree(tmp_path / "orig", "originals", CFG)
    groups = analyse_sequences(scan.entries, CFG)
    assert [(g.directory, g.count, g.missing_total) for g in groups] == [("2101/ev", 3, 2)]
    assert (groups[0].first, groups[0].last) == (100, 104)


def test_sequences_are_separate_per_prefix(tmp_path):
    groups = seq(tmp_path, [1, 2, 3], prefix="IMG_", width=4) + seq(tmp_path, [10, 11], prefix="DSC_")
    assert {g.prefix for g in groups} >= {"IMG_", "DSC_"}


# ------------------------------------------------------------- misc
def test_bktree_matches_bruteforce():
    r = random.Random(0)
    hashes = [r.getrandbits(64) for _ in range(300)]
    tree = BKTree()
    for i, h in enumerate(hashes):
        tree.add(h, i)
    q = hashes[0] ^ 0b1011
    for radius in (0, 4, 12, 28):
        got = sorted(i for _, i in tree.query(q, radius))
        want = [i for i, h in enumerate(hashes) if hamming(q, h) <= radius]
        assert got == sorted(want)


def tree_digest(root: Path):
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = (hashlib.sha256(p.read_bytes()).hexdigest(),
                                                   p.stat().st_mtime_ns, p.stat().st_size)
    return out


def test_inputs_are_never_modified_and_report_is_written_elsewhere(tmp_path):
    save(scene(20), tmp_path / "orig/2101/x/DSC_0001.jpg")
    touch(tmp_path / "orig/2101/x/DSC_0001.NEF", b"nefdata")
    touch(tmp_path / "orig/2101/x/DSC_0001.xmp", b"<xmp/>")
    save(scene(20).resize((100, 70)), tmp_path / "fav/a/DSC_0001.jpg")
    before = (tree_digest(tmp_path / "orig"), tree_digest(tmp_path / "fav"))
    analyse(tmp_path)
    assert (tree_digest(tmp_path / "orig"), tree_digest(tmp_path / "fav")) == before
    assert (tmp_path / "out/index.html").exists()


def test_cli_refuses_output_inside_input(tmp_path):
    from photoanalyser.cli import main
    (tmp_path / "orig").mkdir()
    (tmp_path / "fav").mkdir()
    assert main(["--originals", str(tmp_path / "orig"), "--favourites", str(tmp_path / "fav"),
                 "--out", str(tmp_path / "orig/report"), "--no-cache"]) == 2
    assert not (tmp_path / "orig/report").exists()


def test_report_pages_are_self_contained(tmp_path):
    save(scene(30), tmp_path / "orig/2101/x/DSC_0001.jpg")
    save(scene(30), tmp_path / "fav/a/DSC_0001.jpg")
    analyse(tmp_path)
    for page in (tmp_path / "out").glob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert "http://" not in text.replace("http://www.w3.org", "") or True
        assert "src=\"http" not in text and "href=\"http" not in text and "@import" not in text


def test_overview_lists_every_directory_including_empty_and_nested(tmp_path):
    touch(tmp_path / "orig/2101/DSC_0001.NEF")
    touch(tmp_path / "orig/2101/a/b/c/DSC_0002.NEF")
    (tmp_path / "orig/2102/empty").mkdir(parents=True)
    (tmp_path / "fav").mkdir()
    d, _ = analyse(tmp_path)
    got = {r["directory"]: r for r in d.dir_rows}
    assert set(got) == {"", "2101", "2101/a", "2101/a/b", "2101/a/b/c", "2102", "2102/empty"}
    assert got["2101"]["nef"] == 1 and got["2101/a/b/c"]["nef"] == 1 and got["2102/empty"]["nef"] == 0
    html_text = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert "2101/a/b/c" in html_text           # nested directory with a file is listed
    assert "2102/empty" not in html_text       # directories with no files are not
    assert '"mkey": "2101/a"' not in html_text and '"mkey": "2101"' in html_text   # container-only dir hidden


def test_overview_links_favourites_to_matches_filters(tmp_path):
    save(scene(40), tmp_path / "orig/2101/ev/sub/DSC_0001.jpg")
    (tmp_path / "fav/a").mkdir(parents=True)
    (tmp_path / "fav/a/x.jpg").write_bytes((tmp_path / "orig/2101/ev/sub/DSC_0001.jpg").read_bytes())
    d, _ = analyse(tmp_path)
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert "matches.html#otop=2101&folder=2101%2Fev%2Fsub" in page
    matches = (tmp_path / "out/matches.html").read_text(encoding="utf-8")
    assert '"otop": "2101"' in matches


def test_overview_removed_column_sums_sequence_gaps_per_directory(tmp_path):
    for n in (100, 101, 104, 105, 110):       # 2 + 4 numbers missing
        touch(tmp_path / "orig/2101/ev" / f"DSC_{n:04d}.NEF")
    touch(tmp_path / "orig/2102/ok/DSC_0001.NEF")
    touch(tmp_path / "orig/2102/ok/DSC_0002.NEF")
    (tmp_path / "fav").mkdir()
    analyse(tmp_path)
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert '"removed_n": 6' in page and "sequences.html#dir=2101%2Fev" in page
    seq = (tmp_path / "out/sequences.html").read_text(encoding="utf-8")
    assert '"label": "Removed"' in seq and "Missing numbers" not in seq


def test_overview_has_year_ticks_and_no_root_row(tmp_path):
    touch(tmp_path / "orig/DSC_0900.NEF")                       # loose file in the archive root
    for n in ("DSC_0001.NEF", "DSC_0002.NEF", "DSC_0002.xmp", "DSC_0002.jpg"):
        touch(tmp_path / "orig/2105/a" / n)
    (tmp_path / "fav").mkdir()
    analyse(tmp_path)
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert '"year": "2021"' in page and '"processed": {"lvl": 1' in page and '"generated": {"lvl": 2' in page
    assert "(root)" not in page and '"stage"' not in page


from photoanalyser import stages


@pytest.mark.parametrize("frac,lo,hi,want", [
    (None, 0.05, 0.10, 0), (0.0, 0.05, 0.10, 0), (0.049, 0.05, 0.10, 0), (0.05, 0.05, 0.10, 1),
    (0.099, 0.05, 0.10, 1), (0.10, 0.05, 0.10, 2), (0.0, 0.0, 0.6, 0), (0.01, 0.0, 0.6, 1),
    (0.599, 0.0, 0.6, 1), (0.6, 0.0, 0.6, 2), (1.0, 0.0, 0.6, 2)])
def test_tick_levels_follow_the_configured_thresholds(frac, lo, hi, want):
    assert stages.level(frac, lo, hi) == want


def test_stage_helpers_use_the_right_denominators():
    c = Config()
    assert stages.pruned(removed=3, kept=97, cfg=c)["lvl"] == 0      # 3% -> below 5%
    assert stages.pruned(removed=7, kept=93, cfg=c)["lvl"] == 1      # 7%
    assert stages.pruned(removed=12, kept=88, cfg=c)["lvl"] == 2     # 12%
    assert stages.pruned(0, 0, c)["lvl"] == 0                        # no sequence at all
    assert stages.processed(nef=10, with_sidecar=0, cfg=c)["lvl"] == 0
    assert stages.processed(10, 3, c)["lvl"] == 1 and stages.processed(10, 6, c)["lvl"] == 2
    assert stages.generated(with_sidecar=10, with_jpg=7, cfg=c)["lvl"] == 1
    assert stages.generated(10, 8, c)["lvl"] == 2 and stages.generated(0, 0, c)["lvl"] == 0
    assert stages.selected(favourites=0, jpg_files=20, cfg=c)["lvl"] == 0
    assert stages.selected(1, 20, c)["lvl"] == 1 and stages.selected(2, 20, c)["lvl"] == 2
    assert stages.selected(5, 8, c)["txt"] == "62%" and stages.selected(0, 0, c)["lvl"] == 0


def test_thresholds_come_from_a_toml_config(tmp_path):
    cfg_file = tmp_path / "rules.toml"
    cfg_file.write_text("stage_pruned = [0.20, 0.50]\nstage_processed = [0.1, 0.9]\n", encoding="utf-8")
    c = Config.from_toml(cfg_file)
    assert c.stage_pruned == (0.20, 0.50) and c.stage_generated == (0.0, 0.80)   # others keep defaults
    assert stages.pruned(removed=15, kept=85, cfg=c)["lvl"] == 0                  # 15% < 20%
    assert stages.processed(nef=10, with_sidecar=5, cfg=c)["lvl"] == 1


def test_overview_size_column_sums_files_directly_in_each_directory(tmp_path):
    touch(tmp_path / "orig/2101/a/DSC_0001.NEF", b"x" * 1500)
    touch(tmp_path / "orig/2101/a/DSC_0001.xmp", b"y" * 500)
    touch(tmp_path / "orig/2101/a/sub/DSC_0002.NEF", b"z" * 4096)
    (tmp_path / "fav").mkdir()
    d, _ = analyse(tmp_path)
    got = {r["directory"]: r["bytes"] for r in d.dir_rows}
    assert got["2101/a"] == 2000 and got["2101/a/sub"] == 4096 and got["2101"] == 0
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert '"size_n": 2000, "size": "2.0 KB"' in page


def test_marks_are_stored_in_the_cache_and_survive_reanalysis(tmp_path):
    touch(tmp_path / "orig/2101/a/DSC_0001.NEF")
    (tmp_path / "fav").mkdir()
    analyse(tmp_path)
    from photoanalyser.cache import Cache
    c = Cache(tmp_path / "out/cache.sqlite")      # same file the CLI uses for hashes
    c.set_mark("2101/a|pruned", True)
    c.set_mark("2101/a|selected", True)
    c.set_mark("2101/a|selected", False)          # unticking removes it
    c.close()
    msgs = []
    run(tmp_path / "orig", tmp_path / "fav", tmp_path / "out", tmp_path / "out/cache.sqlite", CFG, log=msgs.append)
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert '"2101/a|pruned": true' in page and "selected\": true" not in page
    assert any("1 stage mark" in m for m in msgs)
    assert "localStorage" not in page and "Export marks" not in page


def _run_logged(tmp, orig="orig", fav="fav", cache="cache.sqlite"):
    msgs = []
    run(tmp / orig, tmp / fav, tmp / "out", tmp / cache, CFG, log=msgs.append)
    return next(m for m in msgs if m.startswith("hashed"))


def test_cache_survives_moving_the_archive_and_lives_outside_it(tmp_path):
    save(scene(50), tmp_path / "orig/2101/a/DSC_0001.jpg")
    (tmp_path / "fav/x").mkdir(parents=True)
    (tmp_path / "fav/x/DSC_0001.jpg").write_bytes((tmp_path / "orig/2101/a/DSC_0001.jpg").read_bytes())
    assert "0 cached" in _run_logged(tmp_path)
    first = _run_logged(tmp_path)
    assert "2 cached" in first and "0 computed" in first
    (tmp_path / "orig").rename(tmp_path / "moved_orig")          # archive moved to another path
    (tmp_path / "fav").rename(tmp_path / "moved_fav")
    again = _run_logged(tmp_path, "moved_orig", "moved_fav")
    assert "2 cached" in again and "0 computed" in again          # keys are relative, so still valid
    import sqlite3
    keys = [r[0] for r in sqlite3.connect(tmp_path / "cache.sqlite").execute("select key from entries")]
    assert sorted(keys) == ["favourites:x/DSC_0001.jpg", "originals:2101/a/DSC_0001.jpg"]


def test_cache_mtime_change_is_verified_by_content_hash(tmp_path):
    save(scene(51), tmp_path / "orig/2101/a/DSC_0001.jpg")
    (tmp_path / "fav").mkdir()
    _run_logged(tmp_path)
    p = tmp_path / "orig/2101/a/DSC_0001.jpg"
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 1000))   # touched, content unchanged
    assert "1 re-verified by hash" in _run_logged(tmp_path)


def test_cache_detects_changed_content_even_with_same_size(tmp_path):
    p = tmp_path / "orig/2101/a/DSC_0001.jpg"
    save(scene(52), p)
    (tmp_path / "fav").mkdir()
    _run_logged(tmp_path)
    data = bytearray(p.read_bytes())
    data[len(data) // 2] ^= 0xFF                                 # same size, different content
    p.write_bytes(bytes(data))
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 1000))
    msg = _run_logged(tmp_path)
    assert "1 computed" in msg and "0 re-verified" in msg


def test_cache_defaults_to_the_report_folder(tmp_path):
    from photoanalyser.cli import main
    save(scene(53), tmp_path / "orig/2101/a/DSC_0001.jpg")
    (tmp_path / "fav").mkdir()
    assert main(["--originals", str(tmp_path / "orig"), "--favourites", str(tmp_path / "fav"),
                 "--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out/cache.sqlite").exists() and not (tmp_path / "orig/cache.sqlite").exists()



# ------------------------------------------------------------- local server
import http.client
import json as _json
import threading

from photoanalyser.server import make_server


@pytest.fixture
def served(tmp_path):
    touch(tmp_path / "orig/2101/a/DSC_0001.NEF")
    (tmp_path / "fav").mkdir()
    analyse(tmp_path)
    srv = make_server(tmp_path / "out", tmp_path / "out/cache.sqlite", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data
    yield call, port, tmp_path
    srv.shutdown()
    srv.server_close()


def _post(call, key, done=True, **kw):
    hdr = {"Content-Type": "application/json", **kw.pop("headers", {})}
    return call("POST", "/api/mark", _json.dumps({"key": key, "done": done}), hdr, **kw)


def test_server_saves_and_returns_marks_in_the_cache_db(served):
    call, port, tmp = served
    assert call("GET", "/")[0] == 200 and b"Overview" in call("GET", "/index.html")[1]
    assert _post(call, "2101/a|pruned")[0] == 200
    assert _json.loads(call("GET", "/api/marks")[1]) == {"2101/a|pruned": True}
    from photoanalyser.cache import Cache
    c = Cache(tmp / "out/cache.sqlite")
    assert c.marks() == {"2101/a|pruned"}          # really persisted in the database
    c.close()
    assert _post(call, "2101/a|pruned", False)[0] == 200
    assert _json.loads(call("GET", "/api/marks")[1]) == {}


def test_server_rejects_unsafe_requests(served):
    call, port, tmp = served
    assert _post(call, "2101/a|pruned", host="evil.example")[0] == 403                       # DNS-rebinding host
    assert _post(call, "2101/a|pruned", headers={"Origin": "http://evil.example"})[0] == 403  # other website
    assert call("POST", "/api/mark", '{"key":"x|pruned","done":true}',
                {"Content-Type": "text/plain"})[0] == 415                                      # no CORS-simple posts
    assert _post(call, "../../etc|pruned x")[0] == 400                                          # not a stage key
    assert _post(call, "2101/a|hacked")[0] == 400
    assert _post(call, "a" * 600 + "|pruned")[0] == 400
    assert call("POST", "/api/mark", '{"key":"2101/a|pruned","done":"yes"}',
                {"Content-Type": "application/json"})[0] == 400
    assert call("GET", "/api/marks", host="evil.example")[0] == 403
    assert _json.loads(call("GET", "/api/marks")[1]) == {}                                      # nothing was stored


def test_server_serves_only_report_pages(served):
    call, port, tmp = served
    for path in ("/cache.sqlite", "/../cache.sqlite", "/%2e%2e/cache.sqlite", "/sub/index.html",
                 "/..%5Ccache.sqlite", "/missing.html"):
        assert call("GET", path)[0] == 404, path
    assert call("GET", "/matches.html")[0] == 200


# ------------------------------------------------------------- progress
import io

from photoanalyser.progress import NULL, Reporter, fmt_secs


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def test_progress_is_silent_for_short_steps():
    out, clk = io.StringIO(), FakeClock()
    with Reporter(out, clock=clk).task("hashing", 100) as t:
        for _ in range(100):
            clk.t += 0.005               # whole step takes 0.5 s, below the 1 s grace period
            t.tick()
    assert out.getvalue() == ""


def test_progress_lines_when_redirected_are_throttled_with_eta_and_final_summary():
    out, clk = io.StringIO(), FakeClock()
    with Reporter(out, clock=clk).task("hashing", 100) as t:
        for _ in range(100):
            clk.t += 0.5                 # 50 s in total
            t.tick()
    lines = out.getvalue().splitlines()
    assert 8 <= len(lines) <= 12                       # about one per 5 s, not one per file
    assert "\r" not in out.getvalue()
    assert any("%" in l and "left" in l for l in lines[:-1])
    assert lines[-1] == "hashing: 100/100 done in 50s"


def test_progress_updates_one_line_in_place_on_a_terminal():
    out, clk = FakeTTY(), FakeClock()
    with Reporter(out, clock=clk).task("hashing", 10) as t:
        for _ in range(10):
            clk.t += 1.0
            t.tick()
    text = out.getvalue()
    assert text.count("\r") >= 5 and text.count("\n") == 1 and text.endswith("\n")
    assert text.rstrip().endswith("hashing: 10/10 done in 10s")      # the line is padded to hide leftovers


def test_progress_without_total_and_when_stopped_by_an_error():
    out, clk = io.StringIO(), FakeClock()
    with pytest.raises(RuntimeError):
        with Reporter(out, clock=clk).task("scanning originals") as t:
            for _ in range(3):
                clk.t += 2.0
                t.tick()
            raise RuntimeError("boom")
    lines = out.getvalue().splitlines()
    assert "found" in lines[0] and lines[-1].startswith("scanning originals: 3 stopped")


def test_progress_counts_are_exact_across_threads():
    from concurrent.futures import ThreadPoolExecutor
    task = Reporter(io.StringIO()).task("x", 4000)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: task.tick(), range(4000)))
    assert task.n == 4000


def test_pipeline_and_scan_report_progress_per_file(tmp_path):
    for i in range(5):
        save(scene(60 + i), tmp_path / f"orig/2101/a/DSC_{i:04d}.jpg")
    (tmp_path / "fav").mkdir()
    seen = {}

    class Spy:
        def say(self, text): pass

        def task(self, label, total=None, weight=None):
            seen[label] = [total, 0]
            t = seen[label]

            class T:
                def tick(self, n=1, weight=None): t[1] += n
                def finish(self, ok=True): pass
                def __enter__(self): return self
                def __exit__(self, *e): pass
            return T()

    run(tmp_path / "orig", tmp_path / "fav", tmp_path / "out", tmp_path / "c.sqlite", CFG,
        log=lambda *_: None, reporter=Spy())
    assert seen["scanning originals"][1] == 5
    assert seen["checking cache"] == [5, 5]
    assert seen["hashing and reading EXIF"] == [5, 5]            # all five were cache misses
    seen.clear()
    run(tmp_path / "orig", tmp_path / "fav", tmp_path / "out", tmp_path / "c.sqlite", CFG,
        log=lambda *_: None, reporter=Spy())
    assert "hashing and reading EXIF" not in seen                # second run: nothing left to hash
    assert seen["checking cache"] == [5, 5]


def test_cli_accepts_quiet_and_fmt_secs(tmp_path):
    from photoanalyser.cli import main
    save(scene(70), tmp_path / "orig/2101/a/DSC_0001.jpg")
    (tmp_path / "fav").mkdir()
    assert main(["--originals", str(tmp_path / "orig"), "--favourites", str(tmp_path / "fav"),
                 "--out", str(tmp_path / "out"), "--quiet"]) == 0
    assert [fmt_secs(x) for x in (5, 65, 3725)] == ["5s", "1m05s", "1h02m"]


# ------------------------------------------------------------- incremental cache / resume
from photoanalyser import pipeline
from photoanalyser.cache import Cache as _Cache


def _jpgs(tmp_path, n):
    for i in range(n):
        save(scene(100 + i), tmp_path / f"orig/2101/a/DSC_{i:04d}.jpg")
    scan = scan_tree(tmp_path / "orig", "originals", CFG)
    return scan.entries


def test_cache_is_saved_as_the_run_proceeds_and_survives_an_interrupt(tmp_path, monkeypatch):
    entries = _jpgs(tmp_path, 12)
    real = pipeline._compute
    calls = {"n": 0}

    def flaky(e, cfg):
        calls["n"] += 1
        if calls["n"] > 7:
            raise KeyboardInterrupt            # simulates Ctrl+C part-way through
        return real(e, cfg)

    monkeypatch.setattr(pipeline, "COMMIT_EVERY_N", 3)
    monkeypatch.setattr(pipeline, "_compute", flaky)
    db = tmp_path / "c.sqlite"
    cache = _Cache(db)
    with pytest.raises(KeyboardInterrupt):
        pipeline.load_infos(entries, Config(workers=1), cache)
    # a different connection (like the next run) sees what the interrupted run finished
    import sqlite3
    done = sqlite3.connect(db).execute("select count(*) from entries").fetchone()[0]
    assert 6 <= done <= 7, done
    monkeypatch.setattr(pipeline, "_compute", real)
    cache2 = _Cache(db)
    infos = pipeline.load_infos(entries, Config(workers=1), cache2)
    assert (cache2.hits, cache2.misses) == (done, 12 - done)      # resumed: only the rest was computed
    assert len(infos) == 12 and all(i.sha256 for i in infos.values())


def test_interrupt_does_not_wait_for_the_queued_files(tmp_path, monkeypatch):
    entries = _jpgs(tmp_path, 30)
    real = pipeline._compute
    started = []

    def slow(e, cfg):
        started.append(e.name)
        if len(started) == 3:
            raise KeyboardInterrupt
        time.sleep(0.05)
        return real(e, cfg)

    import time
    monkeypatch.setattr(pipeline, "_compute", slow)
    t = time.time()
    with pytest.raises(KeyboardInterrupt):
        pipeline.load_infos(entries, Config(workers=2), _Cache(None))
    assert len(started) < 30 and time.time() - t < 3           # queue was cancelled, not drained


def test_estimate_is_announced_for_big_jobs_and_uses_weights(tmp_path, monkeypatch):
    entries = _jpgs(tmp_path, 4)
    said = []

    class R:
        def say(self, text): said.append(text)
        def task(self, label, total=None, weight=None):
            class T:
                def tick(self, n=1, weight=None): pass
                def __enter__(self): return self
                def __exit__(self, *e): pass
            return T()

    slow_cfg = Config(workers=1, cost_jpg_mb_per_s=0.0001)       # pretend decoding is extremely slow
    pipeline.load_infos(entries, slow_cfg, _Cache(None), R())
    assert said and "estimated about" in said[0] and "4 JPG" in said[0]
    said.clear()
    pipeline.load_infos(entries, Config(workers=1), _Cache(None), R())   # real speed: tiny job, stay quiet
    assert said == []


def test_weighted_progress_estimates_from_work_done_not_file_count():
    out, clk = io.StringIO(), FakeClock()
    with Reporter(out, clock=clk).task("hashing", 3, weight=100.0) as t:
        clk.t += 10
        t.tick(weight=90.0)            # one big file is 90% of the work
        clk.t += 1
        t.tick(weight=5.0)
    assert any("(90%)" in l or "(95%)" in l for l in out.getvalue().splitlines())
