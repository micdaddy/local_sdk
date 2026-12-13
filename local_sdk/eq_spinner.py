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

HALF, FULL, CAP, DOT = "\u2584", "\u2588", "\u2580", "\u00b7"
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


def _grad2d(x_norm: float, y_norm: float) -> str:
    stops = [
        (0.0, (28, 128, 255)),
        (0.18, (0, 224, 248)),
        (0.36, (42, 248, 186)),
        (0.54, (148, 255, 112)),
        (0.72, (255, 222, 54)),
        (0.88, (255, 118, 56)),
        (1.0, (255, 46, 138)),
    ]
    t = max(0.0, min(1.0, 0.62 * y_norm + 0.38 * x_norm))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            r, g, b = (int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
            br, bg, bb = max(8, r // 6), max(12, g // 6), max(20, b // 5)
            return f"\x1b[38;2;{r};{g};{b};48;2;{br};{bg};{bb}m"
    return "\x1b[38;2;255;46;138;48;2;42;10;26m"


def _evo_sprites(pct: int, tick: int) -> tuple[list[str], list[str], str]:
    pal = {
        "H": (255, 252, 150),
        "Y": (255, 218, 24),
        "M": (224, 152, 14),
        "S": (156, 82, 22),
        "E": (92, 54, 18),
        "K": (22, 24, 34),
        "R": (255, 58, 62),
        "W": (255, 252, 228),
        "P": (255, 178, 86),
        "O": (246, 112, 22),
        "B": (196, 64, 24),
        "V": (132, 32, 38),
        "U": (84, 24, 28),
        "D": (218, 46, 38),
        "C": (255, 226, 168),
        "A": (214, 168, 108),
        "T": (72, 212, 255),
        "L": (188, 246, 255),
        "G": (56, 188, 108),
        "N": (34, 124, 78),
    }
    fl = "L" if (tick % 6) < 2 else ("W" if (tick % 6) < 4 else "O")
    sp = "L" if (tick % 6) < 2 else ("T" if (tick % 6) < 4 else " ")
    sets = [
        (
            "PICHU / CHARMANDER",
            [
                "  KK        KK  ",
                " KEEK      KEEK ",
                " KEEYK    KYEEK ",
                "  KYHYKKKKYHYK  ",
                f" {sp}KYYYYYYYYYK{sp} ",
                "  KYKYYYYYYKYK  ",
                "  KRRYYYYYYRRK  ",
                "   KYYYYYYYYK   ",
                "  KYYMYYYYMYYK  ",
                "   KMMMMMMMMK   ",
                "   KSSK  KSSK   ",
                "    KK    KK    ",
            ],
            [
                "    KKKKKK      ",
                "   KPPPPPPK     ",
                "  KPPOOOOPPK    ",
                "  KPOOKOOPPK    ",
                f"  KOOOOOOOPK  {fl} ",
                f"   KOOOOOOK  {fl}W{fl}",
                f"  KPOOCCAOPK {fl}O{fl}",
                f"  KPOOCCAAOK  {fl} ",
                "   KOOCCAAOOK   ",
                "    KBBBBBBK    ",
                "    KBBK KBBK   ",
                "     KK   KK    ",
            ],
        ),
        (
            "PIKACHU / CHARMELEON",
            [
                " KK          KK ",
                " KEK        KEK ",
                " KYYK      KYYK ",
                "  KHYKKKKKKYHK  ",
                f" {sp}KYYYYYYYYYYK{sp} ",
                "  KYWKYYYYKWYK  ",
                "  KRRYYYYYYRRK  ",
                "  KYYYYYYYYYYK  ",
                " KYYYYMYYMYYYYK ",
                "  KYYYYYYYYYYK  ",
                "  KMMMK  KMMMK  ",
                "   KKK    KKK   ",
            ],
            [
                "     KK         ",
                "    KDDK        ",
                "   KDPPDK       ",
                "  KDDDDDDK      ",
                f"  KDDOKDDDK  {fl}{fl} ",
                f"   KDDDDDDK {fl}WW{fl}",
                f"  KDDCCAAOK {fl}OO{fl}",
                f"  KDDCCAAODK {fl}{fl} ",
                "   KDDCCAAODK   ",
                "    KBBBBBBK    ",
                "    KVVK KVVK   ",
                "     KK   KK    ",
            ],
        ),
        (
            "RAICHU / CHARIZARD",
            [
                " KEEK      KEEK ",
                "KEHYEK    KEYHEK",
                " KEEK      KEEK ",
                "  KPPPPPPPPPPK  ",
                f" {sp}KPWKPPPPKWPK{sp} ",
                "  KYYPPPPPPYYK  ",
                "  KPPPPPPPPPPK  ",
                " KPOOCCAACCOPPK ",
                " KPOOCCAACCOPPK ",
                "  KBBBBBBBBBBK  ",
                "  KBBBK  KBBBK  ",
                "   KKK    KKK   ",
            ],
            [
                " KUK        KUK ",
                " KDUK      KUDK ",
                "KTLKDDDDDDDDKKLK",
                "KTLKDDWKKWDDKKLK",
                f"KTLKDDDDDDDDK{fl}{fl}{fl}",
                f" KTKDDCCAAODK{fl}W{fl}",
                f"  KKDDCCAAODK{fl}O{fl}",
                "   KDDCCAAODK   ",
                "   KBBBBBBBBK   ",
                "   KVVVK KVVVK  ",
                "    KKK   KKK   ",
                "                ",
            ],
        ),
    ]
    lbl, lg, rg = sets[0 if pct < 34 else (1 if pct < 68 else 2)]

    def walk(g: list[str], ph: float) -> list[str]:
        off, flp = int(2 * (0.5 + 0.5 * math.sin(ph))), math.cos(ph) < 0
        out: list[str] = []
        for y in range(0, 12, 2):
            r1 = (" " * off) + (g[y][::-1] if flp else g[y]) + (" " * (2 - off))
            r2 = (" " * off) + (g[y + 1][::-1] if flp else g[y + 1]) + (" " * (2 - off))
            row = []
            for a, b in zip(r1, r2):
                if a != " " and b != " ":
                    ca, cb = pal[a], pal[b]
                    row.append(
                        f"\x1b[38;2;{ca[0]};{ca[1]};{ca[2]};48;2;{cb[0]};{cb[1]};{cb[2]}m\u2580"
                    )
                elif a != " ":
                    ca = pal[a]
                    row.append(f"\x1b[38;2;{ca[0]};{ca[1]};{ca[2]}m\u2580")
                elif b != " ":
                    cb = pal[b]
                    row.append(f"\x1b[38;2;{cb[0]};{cb[1]};{cb[2]}m\u2584")
                else:
                    row.append(" ")
            out.append("".join(row) + "\x1b[0m")
        return out

    return walk(lg, tick * 0.22), walk(rg, tick * 0.19 + 1.2), lbl


class ThinkingEqualizer:
    def __init__(
        self,
        label: str = "THINKING",
        bands: int = 96,
        fps: float = 18.0,
        est_total: float | None = None,
        step: int | None = None,
        max_steps: int | None = None,
    ) -> None:
        self.label, self.bands, self.interval = label, bands, 1.0 / fps
        self.levels = [0.24] * bands
        self.peaks = [0.0] * bands
        self.vels = [0.0] * bands
        self.holds = [0] * bands
        self._energy, self._gpu, self._last_gpu = 0.36, 0.2, 0.0
        self._tokens, self._start, self._tick = 0, time.perf_counter(), 0
        self._start = time.perf_counter()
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
        self._energy = min(1.0, self._energy + 0.28)
        self.label = mode

    def _dock_layout(self) -> tuple[int, int]:
        sz = shutil.get_terminal_size((80, 24))
        cols, rows = max(40, sz.columns), max(12, sz.lines)
        dock_top = max(5, rows - 7)
        return cols, dock_top

    def _dock_top(self) -> int:
        return max(5, max(12, shutil.get_terminal_size((80, 24)).lines) - 6)

    def start(self) -> ThinkingEqualizer:
        global _ACTIVE
        with self._lock:
            _ACTIVE = self
            if sys.stdout.isatty() and (self._thread is None or not self._thread.is_alive()):
                self._start, self._drawn, self._running = time.perf_counter(), 0, True
                dt = self._dock_top()
                sys.stdout.write(f"\x1b[?25l\x1b[1;{dt - 1}r\x1b[{dt - 1};1H")
                sys.stdout.flush()
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        return self

    def _clear(self) -> None:
        if sys.stdout.isatty() and self._drawn > 0:
            dt = self._dock_top()
            rows_tot = max(12, shutil.get_terminal_size((80, 24)).lines)
            clr = "".join(
                        f"\x1b[{r};1H\x1b[2K" for r in range(max(1, dt - 8), rows_tot + 1)
                    )
            sys.stdout.write(f"\x1b[s{clr}\x1b[u\x1b[r\x1b[?25h")
        else:
            sys.stdout.write("\x1b[?25h")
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
                    dt = self._dock_top()
                    rows_tot = max(12, shutil.get_terminal_size((80, 24)).lines)
            clr = "".join(
                        f"\x1b[{r};1H\x1b[2K" for r in range(max(1, dt - 8), rows_tot + 1)
                    )
                    tps = min(999.9, self._tokens / el)
                    st = (
                        f"S{self._cur_step}/{self._max_steps}"
                        if (self._cur_step and self._max_steps)
                        else "STEP"
                    )
                    trail = (
                        f"\x1b[38;2;29;233;182m  \u2713\x1b[0m "
                        f"\x1b[1;38;2;0;229;255m{self.label:<8}\x1b[0m "
                        f"\x1b[90m|\x1b[0m \x1b[37m{st:<6}\x1b[0m \x1b[90m|\x1b[0m "
                        f"\x1b[38;2;255;213;79m+{self._tokens:>4} tok\x1b[0m "
                        f"\x1b[90m(total: {_SESSION_TOKENS:>5}) | {el:4.1f}s | {tps:5.1f} t/s\x1b[0m\n"  # noqa: E501
                    )
                    sys.stdout.write(f"{clr}\x1b[1;{dt - 1}r\x1b[{dt - 1};1H{trail}\x1b[r\x1b[?25h")
                    self._drawn = 0
                    sys.stdout.flush()

    def _step(self, t: float) -> str:
        return self._frame(t)

    def _frame(self, t: float) -> str:
        self._tick += 1
        now = time.perf_counter()
        if now - self._last_gpu > 0.8:
            self._last_gpu, self._gpu = now, max(0.15, _gpu_util())
        drive = max(self._energy, 0.30 + 0.55 * self._gpu)
        self._energy = max(0.22, self._energy * 0.92)
        el = max(0.001, now - self._start)
        tps = min(999.9, self._tokens / el)
        est = max(0.4, self._est_total)
        frac, rem = (
            (el / est, max(0.1, est - el))
            if el < est
            else (
                0.90 + 0.08 * (1.0 - math.exp(-(el - est) / max(1.0, est))),
                max(0.5, 0.35 * est),
            )
        )
        pct = min(99, max(1, int(round(frac * 100))))
        st = f"S{self._cur_step}/{self._max_steps}" if (self._cur_step and self._max_steps) else ""
        step_frac = (
            ((self._cur_step - 1) / max(1, min(self._max_steps, 6)))
            if (self._cur_step and self._max_steps)
            else 0.0
        )
        evo_pct = min(100, max(0, int(round(pct * 0.65 + step_frac * 35))))
        left_sp, right_sp, evo_lbl = _evo_sprites(evo_pct, self._tick)
        cols = shutil.get_terminal_size((80, 24)).columns
        vb = max(1, min(self.bands, cols - 42))
        rows = [[], [], [], [], [], []]
        for i in range(vb):
            nf = i / max(1, vb - 1)
            w1, w2, w3 = (
                0.5 + 0.5 * math.sin(t * 4.5 - nf * 10.5),
                0.5 + 0.5 * math.cos(t * 2.9 + nf * 16.0),
                0.5 + 0.5 * math.sin(t * 7.2 + nf * 6.5),
            )
            target = min(
                1.0,
                (
                    0.16
                    + 0.84
                    * (0.45 * w1 + 0.35 * w2 + 0.20 * w3)
                    * (0.42 + 0.58 * math.sin(nf * math.pi))
                )
                * drive,
            )
            self.levels[i] = 0.18 * target + 0.82 * self.levels[i]
            if self.levels[i] >= self.peaks[i]:
                self.peaks[i], self.vels[i], self.holds[i] = self.levels[i], 0.0, 15
            elif self.holds[i] > 0:
                self.holds[i] -= 1
            else:
                self.vels[i] += 0.007
                self.peaks[i] = max(0.0, self.peaks[i] - self.vels[i])
            sl, spk = (
                min(12, int(round(self.levels[i] * 12))),
                min(12, int(round(self.peaks[i] * 12))),
            )
            for r_idx in range(6):
                lo = r_idx * 2
                sub = max(0, min(2, sl - lo))
                if sub > 0:
                    col = _grad2d(nf, (lo + sub) / 12.0)
                    rows[r_idx].append(f"{col}{HALF if sub == 1 else FULL}\x1b[0m")
                elif lo < spk <= lo + 2:
                    rows[r_idx].append(f"\x1b[38;2;255;250;205m{CAP}\x1b[0m")
                else:
                    rows[r_idx].append(" ")
        hdr = (
            f"  \x1b[1;38;2;0;229;255m{self.label:<8}\x1b[0m "
            f"\x1b[38;2;255;213;79m{pct:2d}%\x1b[0m "
            f"\x1b[90m|\x1b[0m "
            f"\x1b[37mETA {rem:4.1f}s\x1b[0m "
            f"\x1b[90m|\x1b[0m "
            f"\x1b[38;2;29;233;182m{tps:5.1f} t/s\x1b[0m "
            f"\x1b[90m{st:<6}\x1b[0m "
            f"\x1b[38;2;255;160;64m[{evo_lbl}]\x1b[0m"
        )
        body = [f"  {left_sp[k]} {''.join(rows[5 - k])} {right_sp[k]}" for k in range(6)]
        return "\n".join(body + [hdr])

    def _run(self) -> None:
        t0 = time.perf_counter()
        while not self._stop.is_set():
            fr = self._frame(time.perf_counter() - t0)
            with self._lock:
                if self._stop.is_set() or not self._running:
                    break
                dt = self._dock_top()
                lines = fr.split("\n")
                dock = "".join(f"\x1b[{dt + k};1H\x1b[2K{ln}" for k, ln in enumerate(lines[:7]))
                sys.stdout.write(f"\x1b[?25l\x1b[s{dock}\x1b[u")
                self._drawn = 7
                sys.stdout.flush()
            self._stop.wait(self.interval)
