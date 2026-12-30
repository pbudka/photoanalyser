"""Tunable rules and thresholds. Everything the matching/analysis logic needs is here,
so rules can be changed (via a TOML file) and tested independently."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass
class Config:
    # --- file classification (lower-case, with dot) ---
    jpg_exts: tuple[str, ...] = (".jpg", ".jpeg", ".jfif")
    nef_exts: tuple[str, ...] = (".nef",)
    xmp_exts: tuple[str, ...] = (".xmp",)
    pp3_exts: tuple[str, ...] = (".pp3",)
    year_month_pattern: str = r"^\d{4}$"  # expected top-level folder names in the originals

    # --- visual matching: Hamming distances (of 64 bits) ---
    dhash_tight: int = 6
    phash_tight: int = 8
    dhash_loose: int = 12
    phash_loose: int = 14

    # --- EXIF comparison ---
    time_tolerance_s: float = 1.0          # when either side lacks sub-second info
    time_tolerance_subsec_s: float = 0.05  # when both sides have sub-second info
    require_camera_match: bool = True      # differing camera model counts as a conflict
    metadata_only_requires_subsec: bool = True
    read_nef_exif: bool = True

    # --- matching behaviour ---
    folder_prior_resolves_ambiguity: bool = False  # if False the prior only ranks candidates
    keep_weak_candidates: bool = True              # attach loose visual hits to NO_MATCH results
    max_candidates: int = 8

    # --- albums ---
    dominant_share: float = 0.7  # album is "single-folder" if one original folder holds >= this share

    # --- sequences ---
    rollover_widths: tuple[int, ...] = (4,)  # numeric widths whose counter wraps (Nikon: 4 digits)
    rollover_gap_fraction: float = 0.5       # largest gap must exceed this fraction of the modulus
    rollover_window: int = 1000              # high part must end / low part start within this of the edge
    big_gap_threshold: int = 1000            # larger jumps are "jumps", not missing photos
    min_sequence_digits: int = 3             # shorter trailing numbers are not camera counters

    # --- workflow stage ticks: (below this = no tick, from this = green); grey in between ---
    stage_pruned: tuple[float, float] = (0.05, 0.10)    # removed / (removed + kept)
    stage_processed: tuple[float, float] = (0.0, 0.60)  # NEF with XMP/PP3 / all NEF
    stage_generated: tuple[float, float] = (0.0, 0.80)  # processed NEF with a JPG / processed NEF
    stage_selected: tuple[float, float] = (0.0, 0.10)   # favourites / generated JPGs

    # --- performance (single-thread cost model, used only for the up-front time estimate) ---
    cost_nef_ms: float = 10.0       # reading NEF EXIF touches only the header: cost per file, not per MB
    cost_jpg_mb_per_s: float = 54.0 # JPG decode + perceptual hash throughput
    workers: int = 4

    @classmethod
    def from_toml(cls, path: Path) -> "Config":
        with open(path, "rb") as f:
            raw = tomllib.load(f)
        known = {f.name: f for f in fields(cls)}
        unknown = set(raw) - set(known)
        if unknown:
            raise ValueError(f"Unknown config keys: {', '.join(sorted(unknown))}")
        kwargs = {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()}
        return cls(**kwargs)
