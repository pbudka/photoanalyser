"""Duplicate detection among favourites: exact (byte-identical) vs visual (similar) kept apart."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .bktree import BKTree
from .config import Config
from .hashing import hamming
from .models import FileEntry, FileInfo


@dataclass
class DuplicateGroup:
    kind: str                 # "exact" | "visual"
    members: list[FileEntry]
    scope: str                # "same album" | "across albums"
    note: str = ""


def _scope(members: list[FileEntry]) -> str:
    return "same album" if len({m.directory for m in members}) == 1 else "across albums"


def find_duplicates(favourites: list[FileEntry], infos: dict[str, FileInfo],
                    cfg: Config) -> list[DuplicateGroup]:
    groups: list[DuplicateGroup] = []
    by_sha: dict[str, list[FileEntry]] = defaultdict(list)
    for f in favourites:
        i = infos.get(f.key)
        if i and i.sha256:
            by_sha[i.sha256].append(f)

    exact_keys: set[str] = set()
    reps: list[FileEntry] = []   # one representative per distinct content
    for members in by_sha.values():
        reps.append(members[0])
        if len(members) > 1:
            exact_keys.update(m.key for m in members)
            groups.append(DuplicateGroup("exact", members, _scope(members),
                                         "byte-identical (SHA-256)"))

    # visual groups over distinct contents (union-find through a BK-tree)
    parent = {r.key: r.key for r in reps}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    tree: BKTree[FileEntry] = BKTree()
    for r in reps:
        i = infos[r.key]
        if i.dhash is not None:
            tree.add(i.dhash, r)
    for r in reps:
        i = infos[r.key]
        if i.dhash is None or i.phash is None:
            continue
        for dd, o in tree.query(i.dhash, cfg.dhash_tight):
            if o.key == r.key:
                continue
            oi = infos[o.key]
            if oi.phash is not None and hamming(i.phash, oi.phash) <= cfg.phash_tight:
                parent[find(o.key)] = find(r.key)

    clusters: dict[str, list[FileEntry]] = defaultdict(list)
    for r in reps:
        clusters[find(r.key)].append(r)
    for members in clusters.values():
        if len(members) > 1:
            # expand to every file with that content so locations are complete
            full = [f for m in members for f in by_sha[infos[m.key].sha256]]
            groups.append(DuplicateGroup("visual", full, _scope(full),
                                         "visually similar, not byte-identical - may be a resize, "
                                         "an edit, or a different frame of a burst"))
    groups.sort(key=lambda g: (g.kind, g.members[0].rel))
    return groups
