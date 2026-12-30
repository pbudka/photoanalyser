"""Console progress for long steps (written to stderr).

A step prints nothing until it has run for `delay` seconds, so short runs stay quiet. After that:
 * on a terminal, one line is updated in place (at most every 0.2 s);
 * when output is redirected to a file or pipe, a plain line is written every 5 s, so logs stay small.
Steps may carry a weight (estimated work) so the "time left" reflects real effort, not file count.
"""
from __future__ import annotations

import sys
import threading
import time


def fmt_secs(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


class NullTask:
    def tick(self, n: int = 1, weight: float | None = None) -> None:
        pass

    def finish(self, ok: bool = True) -> None:
        pass

    def __enter__(self) -> "NullTask":
        return self

    def __exit__(self, *exc) -> None:
        pass


class NullReporter:
    def task(self, label: str, total: int | None = None, weight: float | None = None) -> NullTask:
        return NullTask()

    def say(self, text: str) -> None:
        pass


NULL = NullReporter()


class Task:
    def __init__(self, rep: "Reporter", label: str, total: int | None, weight: float | None):
        self._rep, self.label, self.total = rep, label, total
        self.weight_total = weight
        self.n = 0
        self.w = 0.0
        self._t0 = rep.clock()
        self._last = float("-inf")
        self._width = 0
        self._shown = False
        self._finished = False
        self._lock = threading.Lock()

    def tick(self, n: int = 1, weight: float | None = None) -> None:
        with self._lock:
            self.n += n
            self.w += n if weight is None else weight
            now = self._rep.clock()
            if now - self._t0 < self._rep.delay or now - self._last < self._rep.interval:
                return
            self._last = now
            self._write(self._line(now), final=False)

    def finish(self, ok: bool = True) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            if not self._shown:
                return
            took = fmt_secs(self._rep.clock() - self._t0)
            of = f"/{self.total}" if self.total is not None else ""
            self._write(f"{self.label}: {self.n}{of} {'done' if ok else 'stopped'} in {took}", final=True)

    def __enter__(self) -> "Task":
        return self

    def __exit__(self, exc_type, *exc) -> None:
        self.finish(ok=exc_type is None)

    # --- internals
    def _fraction(self) -> float | None:
        if self.weight_total:
            return self.w / self.weight_total
        if self.total:
            return self.n / self.total
        return None

    def _line(self, now: float) -> str:
        elapsed = now - self._t0
        if self.total is None:
            return f"{self.label}: {self.n} found, {fmt_secs(elapsed)}"
        frac = self._fraction()
        pct = int(100 * frac) if frac is not None else 100
        eta = ""
        if frac is not None and 0 < frac < 1 and elapsed > 0:
            eta = f", about {fmt_secs(elapsed * (1 - frac) / frac)} left"
        return f"{self.label}: {self.n}/{self.total} ({pct}%), {fmt_secs(elapsed)} elapsed{eta}"

    def _write(self, text: str, final: bool) -> None:
        out = self._rep.stream
        if self._rep.tty:
            self._width = max(self._width, len(text))
            out.write("\r" + text.ljust(self._width) + ("\n" if final else ""))
        else:
            out.write(text + "\n")
        out.flush()
        self._shown = True


class Reporter:
    def __init__(self, stream=None, delay: float = 1.0, interval: float | None = None, clock=time.monotonic):
        self.stream = stream if stream is not None else sys.stderr
        self.tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self.delay = delay
        self.interval = interval if interval is not None else (0.2 if self.tty else 5.0)
        self.clock = clock

    def task(self, label: str, total: int | None = None, weight: float | None = None) -> Task:
        return Task(self, label, total, weight)

    def say(self, text: str) -> None:
        self.stream.write(text + "\n")
        self.stream.flush()
