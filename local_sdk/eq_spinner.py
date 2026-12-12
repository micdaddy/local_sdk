from __future__ import annotations

import math, os, random, shutil, sys, threading, time

if os.name == "nt":
    os.system("")

BLOCKS = " ▁▂▃▄▅▆▇█"
_ACTIVE: ThinkingEqualizer | None = None


def pulse_active(tokens: int = 1, mode: str = "THINKING") -> None:
    if _ACTIVE is not None:
        _ACTIVE.pulse(tokens=tokens, mode=mode)


class ThinkingEqualizer:
    """Real-time ANSI terminal audio equalizer with peak-hold caps."""

    def __init__(self, label: str = "THINKING", bands: int = 16, fps: float = 20.0) -> None:
        self.label = label
        self.bands = bands
        self.interval = 1.0 / fps
        self.levels = [0.0] * bands
        self.peaks = [0.0] * bands
        self.hold_timers = [0] * bands
        self._energy = 0.25
        self._tokens = 0
        self._start = time.perf_counter()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None

    def pulse(self, tokens: int = 1, mode: str = "THINKING") -> None:
        self._tokens += max(1, tokens)
        self._energy = min(1.0, self._energy + 0.35)
        self.label = mode

    def start(self) -> ThinkingEqualizer:
        global _ACTIVE
        with self._lock:
            _ACTIVE = self
            if sys.stdout.isatty() and (self._thread is None or not self._thread.is_alive()):
                self._start = time.perf_counter()
                self._stop.clear()
                self._running = True
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        return self

    def stop(self) -> None:
        global _ACTIVE
        with self._lock:
            if _ACTIVE is self:
                _ACTIVE = None
            was_running = self._running
            self._running = False
            self._stop.set()
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.join(timeout=0.25)
        if was_running and sys.stdout.isatty():
            with self._lock:
                sys.stdout.write("\r\x1b[2K")
                sys.stdout.flush()

    def _step(self, t: float) -> str:
        energy = self._energy
        self._energy = max(0.15, self._energy * 0.85)
        elapsed = max(0.001, time.perf_counter() - self._start)
        tps = self._tokens / elapsed
        cells: list[str] = []
        cols = shutil.get_terminal_size((80, 24)).columns
        vis_bands = max(4, min(self.bands, (cols - 28) // 2))
        for i in range(vis_bands):
            wave = 0.5 + 0.5 * math.sin(t * 7.5 + i * 0.65)
            target = min(1.0, energy * (0.35 + 0.65 * wave) * random.uniform(0.65, 1.25))
            self.levels[i] = max(target, self.levels[i] * 0.68)
            if self.levels[i] >= self.peaks[i]:
                self.peaks[i] = self.levels[i]
                self.hold_timers[i] = 10
            elif self.hold_timers[i] > 0:
                self.hold_timers[i] -= 1
            else:
                self.peaks[i] = max(0.0, self.peaks[i] - 0.08)
            lvl_idx = min(8, int(round(self.levels[i] * 8)))
            pk_idx = min(8, int(round(self.peaks[i] * 8)))
            if pk_idx > lvl_idx and pk_idx > 0:
                cells.append("\x1b[38;5;220m▔\x1b[0m")
            elif lvl_idx >= 6:
                cells.append(f"\x1b[38;5;48m{BLOCKS[lvl_idx]}\x1b[0m")
            else:
                cells.append(f"\x1b[38;5;39m{BLOCKS[lvl_idx]}\x1b[0m")
        bar = " ".join(cells)
        return f"\r\x1b[2K\x1b[1;36m  {self.label:<8}\x1b[0m {bar}  \x1b[90m[{tps:5.1f} tok/s]\x1b[0m"

    def _run(self) -> None:
        t0 = time.perf_counter()
        while not self._stop.is_set():
            frame = self._step(time.perf_counter() - t0)
            with self._lock:
                if self._stop.is_set() or not self._running:
                    break
                sys.stdout.write(frame)
                sys.stdout.flush()
            self._stop.wait(self.interval)