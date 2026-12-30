"""Filename-counter sequence analysis (per directory and prefix) as a pruning indicator.

Only NEF files are examined: they are the camera originals that get pruned. JPGs are derived files
(exports, resizes, renamed copies) and would fill or invent numbers, hiding real gaps.

A sequence without gaps is *likely* unpruned; this is an indication, not proof.
Four-digit camera counters wrap (9999 -> 0000/0001): that wrap is detected and the two parts
are analysed separately, so it is never reported as thousands of missing photos.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from .config import Config
from .models import FileEntry, Kind

STEM_RE = re.compile(r"^(.*?)(\d+)$")


@dataclass
class Gap:
    after: int
    before: int
    missing: int
    kind: str  # "gap" (a few missing) or "jump" (too large to be missing photos)


@dataclass
class SequenceGroup:
    directory: str
    prefix: str
    width: int
    count: int
    first: int      # chronologically first number
    last: int       # chronologically last number
    gaps: list[Gap] = field(default_factory=list)
    rollover: dict | None = None

    @property
    def missing_total(self) -> int:
        return sum(g.missing for g in self.gaps if g.kind == "gap")

    @property
    def contiguous(self) -> bool:
        return not self.gaps

    def fmt(self, n: int) -> str:
        return f"{self.prefix}{n:0{self.width}d}"


def _segment_gaps(nums: list[int], cfg: Config) -> list[Gap]:
    out = []
    for a, b in zip(nums, nums[1:]):
        if b - a > 1:
            missing = b - a - 1
            out.append(Gap(a, b, missing, "jump" if missing > cfg.big_gap_threshold else "gap"))
    return out


def analyse_sequences(entries: list[FileEntry], cfg: Config,
                      capture_ts: dict[tuple[str, str], float] | None = None) -> list[SequenceGroup]:
    """capture_ts maps (directory, stem.lower()) -> EXIF capture time; used only to confirm a wrap."""
    capture_ts = capture_ts or {}
    stems: dict[tuple[str, str, int], set[int]] = defaultdict(set)
    prefix_case: dict[tuple[str, str, int], str] = {}
    names: dict[tuple[str, str], str] = {}

    for e in entries:
        if e.kind is not Kind.NEF:
            continue
        m = STEM_RE.match(e.stem)
        if not m or len(m.group(2)) < cfg.min_sequence_digits:
            continue
        prefix, digits = m.group(1), m.group(2)
        key = (e.directory, prefix.upper(), len(digits))
        stems[key].add(int(digits))
        prefix_case.setdefault(key, prefix)
        names[(e.directory, e.stem.lower())] = e.stem

    groups: list[SequenceGroup] = []
    for key, nums_set in sorted(stems.items()):
        directory, _, width = key
        nums = sorted(nums_set)
        if len(nums) < 2:
            continue
        prefix = prefix_case[key]
        modulus = 10 ** width
        segments = [nums]
        rollover = None

        if width in cfg.rollover_widths:
            g, i = max((b - a, idx) for idx, (a, b) in enumerate(zip(nums, nums[1:])))
            if (g > cfg.rollover_gap_fraction * modulus
                    and nums[-1] >= modulus - cfg.rollover_window
                    and nums[0] <= cfg.rollover_window):
                low, high = nums[:i + 1], nums[i + 1:]
                t_low = capture_ts.get((directory, f"{prefix}{low[0]:0{width}d}".lower()))
                t_high = capture_ts.get((directory, f"{prefix}{high[-1]:0{width}d}".lower()))
                if t_low is not None and t_high is not None and t_low < t_high:
                    pass  # EXIF says the low numbers are older: not a wrap, just a large jump
                else:
                    segments = [high, low]  # chronological order: high part, then low part
                    rollover = {
                        "from": high[-1], "to": low[0],
                        "missing_across_wrap": (modulus - 1 - high[-1]) + max(0, low[0] - 1),
                        "confirmed_by_exif": t_low is not None and t_high is not None,
                    }

        gaps: list[Gap] = []
        for seg in segments:
            gaps.extend(_segment_gaps(seg, cfg))
        groups.append(SequenceGroup(directory, prefix, width, len(nums),
                                    segments[0][0], segments[-1][-1], gaps, rollover))
    return groups
