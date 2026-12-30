# photoanalyser

Read-only analysis of a RAW/JPG photo archive (`YYMM/...` folders) against a favourites tree
("galeries"). Produces an offline, interlinked HTML report.

    .venv/Scripts/python -m pip install -r requirements.txt
    .venv/Scripts/python -m photoanalyser --originals data/raw --favourites data/galeries --out report
    .venv/Scripts/python -m pytest

Open `report/index.html`. Pages: Overview, Matches, Albums, Duplicates, Sequences, Originals.

* Inputs are only ever opened for reading. `--out` and the cache (`--cache`, default
  `<out>/cache.sqlite`; `--no-cache` to disable) must be outside both trees or the run is refused.
* Long steps report progress on stderr after the first second (in place on a terminal, a line every
  5 s when redirected); `--quiet` turns it off.
* Match confidence: exact (SHA-256) / likely visual / probable (EXIF) / ambiguous / no reliable match.
  Filenames and filesystem dates are never evidence. Uncertain results list all candidates.
* XMP (Adobe Camera Raw) and PP3 (RawTherapee) sidecars are not parsed; their presence marks a NEF as
  processed, and a JPG beside it as the result.
* Thresholds live in `photoanalyser/config.py`; override with `--config rules.toml`
  (same field names, e.g. `dhash_tight = 4`).

## Ticking stages

The overview's Pruned / Processed / Generated / Selected ticks are suggested from your thresholds.
To mark a stage complete yourself, serve the report instead of opening the file:

    .venv/Scripts/python -m photoanalyser serve --out report

then open the printed `http://127.0.0.1:8765/` address. Ticks are written to `report/cache.sqlite`
(the `marks` table), so they survive re-analysis and show in any browser. The server listens on
localhost only. A report opened directly from disk shows the ticks but is read-only.
Marks are keyed by directory path relative to the originals root, so renaming a directory loses its marks.
