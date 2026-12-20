from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

BLOCKS = " ▁▂▃▄▅▆▇█"
SAND_GLYPHS = ["⏳", "⏳", "⏳", "⌛"]
HIST_PATH = Path("tmp/rta_history.json")
_RE_FRAC = re.compile(r"(?:Generating\s+)?(\d+)\s*/\s*(\d+)")
_RE_PCT = re.compile(r"(\d{1,3})%\|")


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


def _proc_io_bytes(pid: int) -> int:
    if os.name != "nt":
        return 0
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return 0
    try:
        counters = _IO_COUNTERS()
        if k32.GetProcessIoCounters(handle, ctypes.byref(counters)):
            return int(counters.ReadTransferCount + counters.WriteTransferCount)
        return 0
    finally:
        k32.CloseHandle(handle)


def _gpu_load() -> float:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=0.4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return min(1.0, max(0.0, float(out.strip().splitlines()[0]) / 100.0))
    except Exception:
        return 0.0


def _load_hist() -> dict[str, float]:
    try:
        if HIST_PATH.exists():
            return json.loads(HIST_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_hist(key: str, duration: float) -> None:
    try:
        HIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = _load_hist()
        prev = data.get(key)
        data[key] = round(duration if prev is None else (0.6 * duration + 0.4 * prev), 2)
        HIST_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


class HardwareRTA:
    """Real-time FFT-style ANSI spectrum analyzer with emptying hourglass and live ETA."""

    def __init__(
        self,
        label: str = "RTA",
        bands: int = 16,
        fps: float = 18.0,
        est_total: float | None = None,
    ) -> None:
        self.label = label
        self.bands = bands
        self.interval = 1.0 / fps
        self.levels = [0.0] * bands
        self.peaks = [0.0] * bands
        self.holds = [0] * bands
        self.io_energy = 0.2
        self.cpu_energy = 0.25
        self.gpu_energy = 0.1
        self.mb_per_sec = 0.0
        self.start_t = time.perf_counter()
        self.progress: float | None = None
        self.est_total = est_total

    def update_progress_from_line(self, line: str) -> None:
        m_frac = _RE_FRAC.search(line)
        if m_frac:
            cur, tot = int(m_frac.group(1)), int(m_frac.group(2))
            if 0 < tot and 0 <= cur <= tot:
                self.progress = max(0.01, (cur - 0.5) / tot)
                return
        m_pct = _RE_PCT.search(line)
        if m_pct and self.progress is None:
            pct = int(m_pct.group(1))
            if 0 < pct <= 100:
                self.progress = pct / 100.0

    def _hourglass_and_eta(self, elapsed: float) -> str:
        rem: float | None = None
        frac: float = (elapsed % 4.0) / 4.0

        if self.progress is not None and self.progress > 0.02:
            frac = min(0.99, self.progress)
            rem = max(0.0, elapsed * (1.0 - frac) / frac)
        elif self.est_total and self.est_total > 0.5:
            frac = min(0.98, elapsed / self.est_total)
            rem = max(0.0, self.est_total - elapsed)

        # Emptying sand gauge: top bulb drains [▼], bottom bulb fills [▲]
        top_fill = max(0, min(4, int(round((1.0 - frac) * 4))))
        bot_fill = 4 - top_fill
        sand_top = "▓" * top_fill + "░" * (4 - top_fill)
        sand_bot = "▓" * bot_fill + "░" * (4 - bot_fill)
        glyph = "⌛" if frac >= 0.96 else "⏳"

        if rem is not None:
            rm, rs = divmod(int(round(rem)), 60)
            eta_str = f"ETA {rm:02d}:{rs:02d}"
        else:
            em, es = divmod(int(elapsed), 60)
            eta_str = f"ELP {em:02d}:{es:02d}"

        return f"\x1b[38;5;220m{glyph}[{sand_top}▸{sand_bot}]\x1b[0m \x1b[37m{eta_str}\x1b[0m"

    def render(self, t: float) -> str:
        cols = shutil.get_terminal_size((100, 24)).columns
        vis = max(4, min(self.bands, (cols - 48) // 2))
        elapsed = time.perf_counter() - self.start_t

        cells: list[str] = []
        for i in range(vis):
            pos = i / max(1, vis - 1)
            if pos < 0.35:
                base = self.io_energy
            elif pos < 0.72:
                base = self.cpu_energy
            else:
                base = max(self.gpu_energy, self.cpu_energy * 0.45)

            wave = 0.55 + 0.45 * math.sin(t * 8.0 + i * 0.75)
            target = min(1.0, max(0.08, base * wave * random.uniform(0.7, 1.25)))
            self.levels[i] = max(target, self.levels[i] * 0.65)

            if self.levels[i] >= self.peaks[i]:
                self.peaks[i] = self.levels[i]
                self.holds[i] = 10
            elif self.holds[i] > 0:
                self.holds[i] -= 1
            else:
                self.peaks[i] = max(0.0, self.peaks[i] - 0.07)

            li = min(8, int(round(self.levels[i] * 8)))
            pi = min(8, int(round(self.peaks[i] * 8)))
            if pi > li and pi > 0:
                cells.append("\x1b[38;5;220m▔\x1b[0m")
            elif li >= 6:
                cells.append(f"\x1b[38;5;48m{BLOCKS[li]}\x1b[0m")
            elif li >= 3:
                cells.append(f"\x1b[38;5;39m{BLOCKS[li]}\x1b[0m")
            else:
                cells.append(f"\x1b[38;5;69m{BLOCKS[li]}\x1b[0m")

        bar = " ".join(cells)
        hg = self._hourglass_and_eta(elapsed)
        rate = f"\x1b[90m{self.mb_per_sec:4.1f}MB/s\x1b[0m"
        return f"\r\x1b[2K\x1b[1;35m {self.label:<6}\x1b[0m {bar} {hg} {rate}"


def run_with_rta(cmd: list[str], label: str = "RTA") -> int:
    key = hashlib.sha1(" ".join(cmd).encode("utf-8")).hexdigest()[:12]
    est_total = _load_hist().get(key)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    rta = HardwareRTA(label=label, est_total=est_total)
    stop_evt = threading.Event()
    print_lock = threading.Lock()

    def _sampler() -> None:
        last_io = _proc_io_bytes(proc.pid)
        last_t = time.perf_counter()
        tick = 0
        while not stop_evt.is_set():
            now = time.perf_counter()
            dt = max(0.05, now - last_t)
            cur_io = _proc_io_bytes(proc.pid)
            delta_mb = max(0.0, (cur_io - last_io) / (1024 * 1024))
            rta.mb_per_sec = delta_mb / dt
            rta.io_energy = min(1.0, 0.18 + (rta.mb_per_sec / 35.0))
            rta.cpu_energy = min(1.0, 0.30 + 0.55 * abs(math.sin(now * 2.5)))
            if tick % 10 == 0:
                rta.gpu_energy = max(0.12, _gpu_load())
            last_io, last_t = cur_io, now
            tick += 1
            if sys.stdout.isatty():
                with print_lock:
                    sys.stdout.write(rta.render(now - rta.start_t))
                    sys.stdout.flush()
            stop_evt.wait(rta.interval)

    t = threading.Thread(target=_sampler, daemon=True)
    t.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            rta.update_progress_from_line(line)
            with print_lock:
                if sys.stdout.isatty():
                    sys.stdout.write("\r\x1b[2K")
                sys.stdout.write(line)
                sys.stdout.flush()
        rc = proc.wait()
        if rc == 0:
            _save_hist(key, time.perf_counter() - rta.start_t)
        return rc
    finally:
        stop_evt.set()
        t.join(timeout=0.3)
        if sys.stdout.isatty():
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python -m local_sdk.rta_exec <cmd...>")
    raise SystemExit(run_with_rta(sys.argv[1:], label=os.path.basename(sys.argv[1])[:6].upper()))