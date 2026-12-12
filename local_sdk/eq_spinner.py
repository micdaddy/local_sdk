from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

if os.name == "nt":
    os.system("")

BLOCKS = " \u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
PEAK_CAP = "\u2580"
HIST_PATH = Path("tmp/eq_history.json")
_ACTIVE: ThinkingEqualizer | None = None
_SESSION_TOKENS = 0


def reset_session_tokens() -> None:
    global _SESSION_TOKENS
    _SESSION_TOKENS = 0


def get_session_tokens() -> int:
    return _SESSION_TOKENS


def add_session_tokens(tokens: int) -> int:
    global _SESSION_TOKENS
    _SESSION_TOKENS += max(0, tokens)
    return _SESSION_TOKENS


def pulse_active(tokens: int = 1, mode: str = "THINKING") -> None:
    if _ACTIVE is not None:
        _ACTIVE.pulse(tokens=tokens, mode=mode)


def _gpu_util() -> float:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=0.25,
        )
        return min(1.0, max(0.0, float(out.strip().splitlines()[0]) / 100.0))
    except Exception:
        return 0.0


def _load_est(label: str) -> float:
    try:
        if HIST_PATH.exists():
            v = float(json.loads(HIST_PATH.read_text(encoding="utf-8")).get(label.upper(), 0.0))
            if v > 0.2:
                return v
    except Exception:
        pass
    return 1.8 if label.upper() == "TOOL" else 4.5


def _save_est(label: str, elapsed: float) -> None:
    if elapsed < 0.15:
        return
    try:
        HIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        d = json.loads(HIST_PATH.read_text(encoding="utf-8")) if HIST_PATH.exists() else {}
        k = label.upper()
        d[k] = round(0.65 * elapsed + 0.35 * float(d.get(k, elapsed)), 2)
        HIST_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except Exception:
        pass


def _aurora(pos: float) -> str:
    stops = [
        (0.0, (41, 121, 255)),
        (0.30, (0, 229, 255)),
        (0.60, (29, 233, 182)),
        (0.82, (255, 213, 79)),
        (1.0, (255, 112, 67)),
    ]
    t = max(0.0, min(1.0, pos))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            return f"\x1b[38;2;{int(c0[0] + (c1[0] - c0[0]) * f)};{int(c0[1] + (c1[1] - c0[1]) * f)};{int(c0[2] + (c1[2] - c0[2]) * f)}m"  # noqa: E501
    return "\x1b[38;2;255;112;67m"


class ThinkingEqualizer:
    def __init__(
        self,
        label: str = "THINKING",
        bands: int = 28,
        fps: float = 30.0,
        est_total: float | None = None,
        step: int | None = None,
        max_steps: int | None = None,
    ) -> None:
        self.label, self.bands, self.interval = label, bands, 1.0 / fps
        self.levels, self.peaks, self.vels, self.holds = (
            [0.0] * bands,
            [0.0] * bands,
            [0.0] * bands,
            [0] * bands,
        )
        self._energy, self._gpu, self._last_gpu = 0.32, 0.2, 0.0
        self._tokens, self._start = 0, time.perf_counter()
        self._est_total = est_total if (est_total and est_total > 0) else _load_est(label)
        self._cur_step, self._max_steps = step, max_steps
        self._drawn, self._stop, self._lock, self._running, self._thread = (
            0,
            threading.Event(),
            threading.Lock(),
            False,
            None,
        )

    def pulse(self, tokens: int = 1, mode: str = "THINKING") -> None:
        inc = max(1, tokens)
        self._tokens += inc
        add_session_tokens(inc)
        self._energy = min(1.0, self._energy + 0.25)
        self.label = mode

    def start(self) -> ThinkingEqualizer:
        global _ACTIVE
        with self._lock:
            _ACTIVE = self
            if sys.stdout.isatty() and (self._thread is None or not self._thread.is_alive()):
                self._start, self._drawn, self._running = time.perf_counter(), 0, True
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        return self

    def _clear(self) -> None:
        if self._drawn == 3:
            sys.stdout.write("\r\x1b[2K\x1b[1A\r\x1b[2K\x1b[1A\r\x1b[2K")
        elif self._drawn == 2:
            sys.stdout.write("\r\x1b[2K\x1b[1A\r\x1b[2K")
        elif self._drawn == 1:
            sys.stdout.write("\r\x1b[2K")
        self._drawn = 0

    def stop(self) -> None:
        global _ACTIVE
        with self._lock:
            if _ACTIVE is self:
                _ACTIVE = None
            was, self._running = self._running, False
            self._stop.set()
            t, self._thread = self._thread, None
        if t and t.is_alive():
            t.join(timeout=0.25)
        if was:
            el = max(0.001, time.perf_counter() - self._start)
            _save_est(self.label, el)
            if sys.stdout.isatty():
                with self._lock:
                    self._clear()
                    tps = min(999.9, self._tokens / el)
                    st = (
                        f"S{self._cur_step}/{self._max_steps}"
                        if (self._cur_step and self._max_steps)
                        else "STEP"
                    )
                    sys.stdout.write(
                        f"\x1b[38;2;29;233;182m  \u2713\x1b[0m \x1b[1;38;2;0;229;255m{self.label:<8}\x1b[0m \x1b[90m|\x1b[0m \x1b[37m{st:<6}\x1b[0m \x1b[90m|\x1b[0m \x1b[38;2;255;213;79m+{self._tokens:>4} tok\x1b[0m \x1b[90m(total: {_SESSION_TOKENS:>5}) | {el:4.1f}s | {tps:5.1f} t/s\x1b[0m\n"  # noqa: E501
                    )
                    sys.stdout.flush()

    def _frame(self, t: float) -> str:
        now = time.perf_counter()
        if now - self._last_gpu > 0.8:
            self._last_gpu = now
            self._gpu = max(0.15, _gpu_util())
        drive = max(self._energy, 0.28 + 0.55 * self._gpu)
        self._energy = max(0.20, self._energy * 0.92)
        el = max(0.001, now - self._start)
        tps = min(999.9, self._tokens / el)
        est = max(0.4, self._est_total)
        frac, rem = (
            (el / est, max(0.1, est - el))
            if el < est
            else (0.90 + 0.08 * (1.0 - math.exp(-(el - est) / max(1.0, est))), max(0.5, 0.35 * est))
        )
        pct = min(99, max(1, int(round(frac * 100))))
        st = f"S{self._cur_step}/{self._max_steps}" if (self._cur_step and self._max_steps) else ""
        vb = max(10, min(self.bands, (shutil.get_terminal_size((80, 24)).columns - 4) // 3))
        top_c, bot_c = [], []
        for i in range(vb):
            nf = i / max(1, vb - 1)
            w1 = 0.5 + 0.5 * math.sin(t * 3.8 - nf * 5.2)
            w2 = 0.5 + 0.5 * math.cos(t * 2.3 + nf * 8.4)
            w3 = 0.5 + 0.5 * math.sin(t * 6.1 + nf * 3.1)
            env = 0.45 + 0.55 * math.sin(nf * math.pi)
            target = min(1.0, (0.18 + 0.82 * (0.45 * w1 + 0.35 * w2 + 0.20 * w3) * env) * drive)
            self.levels[i] = 0.28 * target + 0.72 * self.levels[i]
            if self.levels[i] >= self.peaks[i]:
                self.peaks[i], self.vels[i], self.holds[i] = self.levels[i], 0.0, 16
            elif self.holds[i] > 0:
                self.holds[i] -= 1
            else:
                self.vels[i] += 0.008
                self.peaks[i] = max(0.0, self.peaks[i] - self.vels[i])
            sl, spk = (
                min(16, int(round(self.levels[i] * 16))),
                min(16, int(round(self.peaks[i] * 16))),
            )
            bi, ti = min(8, sl), max(0, sl - 8)
            bot_c.append(
                f"{_aurora(bi / 16.0)}{BLOCKS[bi] * 2}\x1b[0m"
                if bi > 0
                else (
                    f"\x1b[38;2;255;248;225m{PEAK_CAP * 2}\x1b[0m"
                    if 0 < spk <= 8
                    else "\x1b[38;2;35;46;62m\u2581\u2581\x1b[0m"
                )
            )
            top_c.append(
                f"{_aurora((8 + ti) / 16.0)}{BLOCKS[ti] * 2}\x1b[0m"
                if ti > 0
                else (f"\x1b[38;2;255;248;225m{PEAK_CAP * 2}\x1b[0m" if spk > 8 else "  ")
            )
        hdr = f"  \x1b[1;38;2;0;229;255m{self.label:<8}\x1b[0m \x1b[38;2;255;213;79m{pct:2d}%\x1b[0m \x1b[90m|\x1b[0m \x1b[37mETA {rem:4.1f}s\x1b[0m \x1b[90m|\x1b[0m \x1b[38;2;29;233;182m{tps:5.1f} t/s\x1b[0m \x1b[90m{st:<6}\x1b[0m"  # noqa: E501
        return f"{hdr}\n  {' '.join(top_c)}\n  {' '.join(bot_c)}"

    def _run(self) -> None:
        t0 = time.perf_counter()
        while not self._stop.is_set():
            fr = self._frame(time.perf_counter() - t0)
            with self._lock:
                if self._stop.is_set() or not self._running:
                    break
                self._clear()
                sys.stdout.write(fr)
                self._drawn = 3
                sys.stdout.flush()
            self._stop.wait(self.interval)
