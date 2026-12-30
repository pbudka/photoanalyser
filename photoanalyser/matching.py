"""Match favourite JPGs to original JPGs using independent evidence.

Evidence used: SHA-256 (exact), perceptual hashes (visual), EXIF (supporting), and - only as a
ranking aid - which original folders the album's already-established matches came from.
Filenames and filesystem dates are NEVER used to decide a match.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import Enum

from .bktree import BKTree
from .config import Config
from .hashing import hamming
from .models import FileEntry, FileInfo, PhotoMeta


class Confidence(str, Enum):
    EXACT = "exact"
    LIKELY_VISUAL = "likely_visual"
    PROBABLE_METADATA = "probable_metadata"
    AMBIGUOUS = "ambiguous"
    NO_MATCH = "no_match"


ESTABLISHED = (Confidence.EXACT, Confidence.LIKELY_VISUAL, Confidence.PROBABLE_METADATA)


@dataclass
class Candidate:
    entry: FileEntry
    dhash_dist: int | None = None
    phash_dist: int | None = None
    exif: str = "unknown"          # agree | conflict | unknown
    exif_note: str = ""
    prior: int = 0                 # established matches of this album from the candidate's folder
    same_name: bool = False        # informational only

    def describe(self) -> str:
        bits = []
        if self.dhash_dist is not None:
            bits.append(f"dHash {self.dhash_dist}, pHash {self.phash_dist}")
        bits.append(f"EXIF {self.exif}" + (f" ({self.exif_note})" if self.exif_note else ""))
        if self.prior:
            bits.append(f"{self.prior} album match(es) from this folder")
        if self.same_name:
            bits.append("same filename")
        return f"{self.entry.rel}: " + "; ".join(bits)


@dataclass
class MatchResult:
    favourite: FileEntry
    confidence: Confidence
    original: FileEntry | None = None
    candidates: list[Candidate] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


def compare_exif(a: PhotoMeta | None, b: PhotoMeta | None, cfg: Config) -> tuple[str, str]:
    """('agree'|'conflict'|'unknown', note). Needs capture time on both sides to say anything."""
    if not a or not b or a.captured is None or b.captured is None:
        return "unknown", "no capture time on one side"
    if cfg.require_camera_match and a.model and b.model and a.model != b.model:
        return "conflict", f"camera {a.model} vs {b.model}"
    ta, tb = a.ts, b.ts
    both_subsec = bool(a.subsec and b.subsec)
    tol = cfg.time_tolerance_subsec_s if both_subsec else cfg.time_tolerance_s
    delta = abs(ta - tb)
    if delta <= tol:
        return "agree", ("capture time + sub-second" if both_subsec else "capture time (1s resolution)")
    return "conflict", f"capture time differs by {delta:.2f}s"


def _subsec_precise(a: PhotoMeta | None, b: PhotoMeta | None) -> bool:
    return bool(a and b and a.subsec and b.subsec)


class Matcher:
    def __init__(self, originals: list[FileEntry], infos: dict[str, FileInfo], cfg: Config):
        self.cfg = cfg
        self.infos = infos
        self.originals = [e for e in originals if infos.get(e.key) and infos[e.key].sha256]
        self.by_sha: dict[str, list[FileEntry]] = defaultdict(list)
        self.tree: BKTree[FileEntry] = BKTree()
        self.by_second: dict[int, list[FileEntry]] = defaultdict(list)
        for e in self.originals:
            i = infos[e.key]
            self.by_sha[i.sha256].append(e)
            if i.dhash is not None:
                self.tree.add(i.dhash, e)
            if i.meta and i.meta.ts is not None:
                self.by_second[int(i.meta.ts)].append(e)

    # ------------------------------------------------------------------ public
    def match_all(self, favourites: list[FileEntry]) -> list[MatchResult]:
        results: dict[str, MatchResult] = {}
        pending: list[FileEntry] = []

        # pass 1: content-only evidence; establishes album -> folder priors
        for f in favourites:
            info = self.infos.get(f.key)
            if not info or not info.sha256:
                results[f.key] = MatchResult(f, Confidence.NO_MATCH,
                                             evidence=["file could not be read"
                                                       + (f" ({info.error})" if info and info.error else "")])
                continue
            r = self._exact(f, info)
            if r:
                results[f.key] = r
            else:
                pending.append(f)

        prior: dict[str, Counter] = defaultdict(Counter)

        def learn(r: MatchResult) -> None:
            if r.confidence in ESTABLISHED and r.original:
                prior[r.favourite.directory][r.original.directory] += 1

        for r in results.values():
            learn(r)

        # pass 2: visual / metadata evidence; the folder prior only ranks candidates
        for f in pending:
            r = self._visual_meta(f, self.infos[f.key], prior[f.directory])
            results[f.key] = r
            learn(r)
        return [results[f.key] for f in favourites]

    # ----------------------------------------------------------------- stages
    def _exact(self, f: FileEntry, info: FileInfo) -> MatchResult | None:
        hits = self.by_sha.get(info.sha256 or "")
        if not hits:
            return None
        cands = [Candidate(h, 0, 0, same_name=h.name.lower() == f.name.lower()) for h in hits]
        if len(hits) == 1:
            return MatchResult(f, Confidence.EXACT, hits[0], cands,
                               ["byte-identical (SHA-256) to the original"])
        return MatchResult(
            f, Confidence.EXACT, None, cands,
            [f"byte-identical (SHA-256) to {len(hits)} identical files in the originals; "
             "which one was the source cannot be told - review candidates"])

    def _visual_meta(self, f: FileEntry, info: FileInfo, prior: Counter) -> MatchResult:
        cfg = self.cfg
        cands: dict[str, Candidate] = {}

        # visual candidates
        if info.dhash is not None and info.phash is not None:
            for dd, e in self.tree.query(info.dhash, cfg.dhash_loose):
                oi = self.infos[e.key]
                pd = hamming(info.phash, oi.phash) if oi.phash is not None else 64
                if pd <= cfg.phash_loose:
                    cands[e.key] = Candidate(e, dd, pd)

        # metadata candidates (same capture time/camera, with sub-second precision)
        m = info.meta
        if m and m.ts is not None:
            sec = int(m.ts)
            for s in (sec - 1, sec, sec + 1):
                for e in self.by_second.get(s, []):
                    if e.key in cands:
                        continue
                    verdict, note = compare_exif(m, self.infos[e.key].meta, cfg)
                    if verdict == "agree" and (_subsec_precise(m, self.infos[e.key].meta)
                                               or not cfg.metadata_only_requires_subsec):
                        cands[e.key] = Candidate(e)

        for c in cands.values():
            c.exif, c.exif_note = compare_exif(m, self.infos[c.entry.key].meta, cfg)
            c.prior = prior.get(c.entry.directory, 0)
            c.same_name = c.entry.name.lower() == f.name.lower()

        def tight(c: Candidate) -> bool:
            return (c.dhash_dist is not None and c.dhash_dist <= cfg.dhash_tight
                    and c.phash_dist is not None and c.phash_dist <= cfg.phash_tight)

        def rank(c: Candidate):
            return (-(c.exif == "agree"), -c.prior,
                    (c.dhash_dist if c.dhash_dist is not None else 99)
                    + (c.phash_dist if c.phash_dist is not None else 99))

        ordered = sorted(cands.values(), key=rank)[: cfg.max_candidates * 2]
        notes: list[str] = []

        # an EXIF conflict (both sides have the data and it contradicts) rules a candidate out
        conflicted = [c for c in ordered if c.exif == "conflict"]
        viable = [c for c in ordered if c.exif != "conflict"]
        if conflicted:
            notes.append(f"{len(conflicted)} visually similar candidate(s) excluded: EXIF contradicts")

        visual = [c for c in viable if tight(c)]
        meta_ok = [c for c in viable if c.exif == "agree"
                   and (tight(c) or c.dhash_dist is None or _loose(c, cfg))]
        shown = (visual or meta_ok or viable)[: cfg.max_candidates]

        if len(visual) == 1:
            c = visual[0]
            decisive = (c.exif == "agree" and _precise(m, self.infos[c.entry.key].meta)
                        and any(tight(x) for x in conflicted))
            if decisive:
                # other near-identical frames exist; EXIF capture time is what tells them apart
                return MatchResult(
                    f, Confidence.PROBABLE_METADATA, c.entry, [c] + [x for x in conflicted if tight(x)],
                    [f"visually close (dHash {c.dhash_dist}, pHash {c.phash_dist}); "
                     "EXIF capture time (sub-second) agrees"] + notes)
            ev = [f"perceptual hashes close (dHash {c.dhash_dist}, pHash {c.phash_dist}); "
                  "not byte-identical (resized / recompressed / metadata changed)"]
            ev.append("EXIF agrees: " + c.exif_note if c.exif == "agree"
                      else "no EXIF capture time to confirm; visual evidence only")
            return MatchResult(f, Confidence.LIKELY_VISUAL, c.entry, [c], ev + notes)

        if len(visual) > 1:
            agreeing = [c for c in visual if c.exif == "agree" and _precise(m, self.infos[c.entry.key].meta)]
            if len(agreeing) == 1:
                c = agreeing[0]
                return MatchResult(
                    f, Confidence.PROBABLE_METADATA, c.entry, visual[: cfg.max_candidates],
                    [f"{len(visual)} visually similar originals (burst?); only this one matches the "
                     "EXIF capture time with sub-second precision"] + notes)
            ev = [f"{len(visual)} visually similar originals; cannot choose one"] + notes
            if cfg.folder_prior_resolves_ambiguity:
                top = [c for c in visual if c.prior > 0]
                if len(top) == 1:
                    return MatchResult(f, Confidence.PROBABLE_METADATA, top[0].entry, visual,
                                       ev + ["chosen by folder correspondence (configured to resolve ties)"])
            return MatchResult(f, Confidence.AMBIGUOUS, None, visual[: cfg.max_candidates], ev)

        if meta_ok:
            if len(meta_ok) == 1:
                c = meta_ok[0]
                return MatchResult(
                    f, Confidence.PROBABLE_METADATA, c.entry, [c],
                    ["EXIF capture time (sub-second) and camera agree"
                     + (f"; weak visual similarity (dHash {c.dhash_dist}, pHash {c.phash_dist})"
                        if c.dhash_dist is not None else "; no usable visual similarity")] + notes)
            return MatchResult(f, Confidence.AMBIGUOUS, None, meta_ok[: cfg.max_candidates],
                               [f"{len(meta_ok)} originals share the EXIF capture time"] + notes)

        ev = ["no original is visually close or EXIF-consistent"] + notes
        weak = shown if cfg.keep_weak_candidates else []
        if weak:
            ev.append("weak candidates listed for manual review only")
        return MatchResult(f, Confidence.NO_MATCH, None, weak, ev)


def _precise(a: PhotoMeta | None, b: PhotoMeta | None) -> bool:
    return _subsec_precise(a, b)


def _loose(c: Candidate, cfg: Config) -> bool:
    return (c.dhash_dist is not None and c.dhash_dist <= cfg.dhash_loose
            and c.phash_dist is not None and c.phash_dist <= cfg.phash_loose)
