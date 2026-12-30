"""Album <-> original folder correspondence, derived from established matches only."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .config import Config
from .matching import ESTABLISHED, Confidence, MatchResult
from .models import FileEntry


@dataclass
class AlbumFolderLink:
    folder: str
    matched: int
    exact: int
    share: float             # of this album's matched photos
    folder_jpgs: int         # JPGs in that original folder
    coverage: float          # fraction of that folder's JPGs present in the album


@dataclass
class AlbumReport:
    album: str
    group: str
    total: int
    counts: dict[str, int]
    links: list[AlbumFolderLink] = field(default_factory=list)
    verdict: str = ""
    evidence: str = ""


def analyse_albums(results: list[MatchResult], original_jpgs: list[FileEntry],
                   cfg: Config) -> list[AlbumReport]:
    per_folder_jpgs = Counter(e.directory for e in original_jpgs)
    by_album: dict[str, list[MatchResult]] = defaultdict(list)
    for r in results:
        by_album[r.favourite.directory].append(r)

    reports: list[AlbumReport] = []
    for album, rs in sorted(by_album.items()):
        counts = Counter(r.confidence.value for r in rs)
        group = album.split("/")[0] if "/" in album else ""
        rep = AlbumReport(album or "(root)", group, len(rs),
                          {c.value: counts.get(c.value, 0) for c in Confidence})

        folders = Counter()
        exact = Counter()
        for r in rs:
            if r.confidence in ESTABLISHED and r.original:
                folders[r.original.directory] += 1
                if r.confidence is Confidence.EXACT:
                    exact[r.original.directory] += 1
        total = sum(folders.values())
        for folder, n in folders.most_common():
            jp = per_folder_jpgs.get(folder, 0)
            rep.links.append(AlbumFolderLink(folder or "(root)", n, exact[folder],
                                             n / total if total else 0, jp, n / jp if jp else 0))

        if not total:
            rep.verdict = "no established match"
            rep.evidence = "no favourite in this album could be matched with confidence"
        elif len(folders) == 1:
            rep.verdict = "single folder"
            rep.evidence = f"all {total} matched photos come from {rep.links[0].folder}"
        elif rep.links[0].share >= cfg.dominant_share:
            rep.verdict = "mostly one folder"
            rep.evidence = (f"{rep.links[0].matched}/{total} matched photos from {rep.links[0].folder}; "
                            f"{len(folders) - 1} other folder(s) contribute the rest")
        else:
            rep.verdict = "multiple folders"
            rep.evidence = f"matched photos are spread over {len(folders)} original folders (thematic album?)"
        unresolved = counts.get("ambiguous", 0) + counts.get("no_match", 0)
        if unresolved:
            rep.evidence += f"; {unresolved} photo(s) unresolved"
        reports.append(rep)
    return reports
