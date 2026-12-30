"""Plain data types shared across modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path, PurePosixPath


class Kind(str, Enum):
    NEF = "nef"
    JPG = "jpg"
    XMP = "xmp"
    PP3 = "pp3"
    OTHER = "other"


@dataclass(frozen=True)
class FileEntry:
    label: str        # "originals" or "favourites"
    rel: str          # POSIX path relative to the tree root
    abs_path: Path
    kind: Kind
    size: int
    mtime: float      # informational only; never used as evidence

    @property
    def key(self) -> str:
        return f"{self.label}:{self.rel}"

    @property
    def directory(self) -> str:
        parent = PurePosixPath(self.rel).parent.as_posix()
        return "" if parent == "." else parent

    @property
    def name(self) -> str:
        return PurePosixPath(self.rel).name

    @property
    def stem(self) -> str:
        return PurePosixPath(self.rel).stem


@dataclass
class PhotoMeta:
    make: str | None = None
    model: str | None = None
    captured: datetime | None = None   # naive local time as written by the camera
    subsec: str | None = None          # digits after the decimal point
    lens: str | None = None
    exposure: str | None = None
    fnumber: str | None = None
    iso: str | None = None
    width: int | None = None
    height: int | None = None

    @property
    def ts(self) -> float | None:
        """Capture time as seconds (naive time treated as UTC), including sub-second part."""
        if self.captured is None:
            return None
        t = self.captured.replace(tzinfo=timezone.utc).timestamp()
        if self.subsec and self.subsec.isdigit():
            t += float("0." + self.subsec)
        return t

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in
             ("make", "model", "subsec", "lens", "exposure", "fnumber", "iso", "width", "height")}
        d["captured"] = self.captured.isoformat() if self.captured else None
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "PhotoMeta":
        d = dict(d)
        cap = d.pop("captured", None)
        return cls(captured=datetime.fromisoformat(cap) if cap else None, **d)


@dataclass
class FileInfo:
    sha256: str | None = None
    dhash: int | None = None
    phash: int | None = None
    meta: PhotoMeta | None = None
    error: str | None = None


@dataclass
class ScanResult:
    entries: list[FileEntry] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)  # every directory, POSIX-relative; "" = root
