"""Workflow stage indicators per directory: pruned -> processed -> generated -> selected.

Each stage has three levels from heuristics (0 = no tick, 1 = grey tick, 2 = green tick). The user
can additionally mark a stage complete by hand in the report; that is stored by the report page,
not computed here. Thresholds are fractions and live in Config.
"""
from __future__ import annotations

from .config import Config


def level(frac: float | None, lo: float, hi: float) -> int:
    """0 below `lo` (or nothing at all), 1 below `hi`, 2 from `hi` upwards."""
    if frac is None or frac <= 0 or frac < lo:
        return 0
    return 1 if frac < hi else 2


def _result(frac: float | None, lo: float, hi: float, what: str) -> dict:
    lvl = level(frac, lo, hi)
    if frac is None:
        return {"lvl": 0, "txt": "\u2013", "tip": f"{what}: nothing to measure."}
    grey = f"grey from {lo:.0%}, " if lo > 0 else "grey above 0%, "
    return {"lvl": lvl, "txt": f"{frac:.0%}",
            "tip": f"{what} ({frac:.1%}). {grey}green from {hi:.0%}."}


def pruned(removed: int, kept: int, cfg: Config) -> dict:
    """Share of the filename-counter range that is missing (removed / (removed + kept))."""
    total = removed + kept
    frac = removed / total if total else None
    return _result(frac, *cfg.stage_pruned, f"{removed} number(s) removed, {kept} kept")


def processed(nef: int, with_sidecar: int, cfg: Config) -> dict:
    """NEFs that have an XMP or PP3, out of all NEFs."""
    frac = with_sidecar / nef if nef else None
    return _result(frac, *cfg.stage_processed, f"{with_sidecar} of {nef} NEF have XMP/PP3")


def generated(with_sidecar: int, with_jpg: int, cfg: Config) -> dict:
    """Processed NEFs that have a JPG beside them."""
    frac = with_jpg / with_sidecar if with_sidecar else None
    return _result(frac, *cfg.stage_generated, f"{with_jpg} of {with_sidecar} processed NEF have a JPG")


def selected(favourites: int, jpg_files: int, cfg: Config) -> dict:
    """Favourites matched to this directory, relative to all JPG files in it.

    All JPGs are used, not only those paired with a NEF: a generated JPG may carry a different name
    (e.g. DSC_6670f.jpg), and a favourite can only come from a JPG that exists here.
    """
    frac = favourites / jpg_files if jpg_files else None
    return _result(frac, *cfg.stage_selected, f"{favourites} favourite(s) from {jpg_files} JPG(s)")
