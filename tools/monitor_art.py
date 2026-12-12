import math

from nes_cameos import CAMEOS, DUCK_FRAMES, NES_PAL

PAL = {
    **{f"N_{k}": v for k, v in NES_PAL.items()},
    ".": None,
    "K": (22, 24, 30),
    "Y": (255, 224, 0),
    "D": (212, 160, 0),
    "R": (255, 38, 78),
    "W": (255, 255, 255),
    "O": (255, 109, 0),
    "A": (224, 52, 36),
    "C": (255, 218, 150),
    "T": (0, 229, 255),
    "F": (255, 23, 68),
    "G": (255, 168, 0),
    "L": (255, 248, 130),
    "E": (26, 94, 42),
    "M": (46, 139, 64),
    "S": (88, 178, 72),
    "B": (110, 72, 42),
    "N": (146, 100, 62),
    "P": (178, 132, 86),
}
STAGES = [
    (
        "PIKACHU vs CHARMANDER",
        [
            "...KK........KK...",
            "...KKK......KKK...",
            "....KYYKKKKYYK....",
            "....KYYYYYYYYK....",
            "...KYYWYYYYWYYK...",
            "...KRRYYYYYYRRK...",
            "....KYYYYYYYYK....",
            "....KYYYYYYYYK....",
            ".....KYYYYYYK.....",
            ".....KK....KK.....",
        ],
        [
            ".....KKKKKK.......",
            "....KOOOOOOK......",
            "...KOOTOOOTOK.....",
            "...KOOOOOOOOOK....",
            "....KOOOOOOOK...FL",
            "....KOBBBBOK...FGL",
            "....KOBBBBOK....FK",
            ".....KOOOOOK...K..",
            ".....KOOOOOKK.....",
            ".....KK..KK.......",
        ],
    ),
    (
        "PIKACHU vs CHARMELEON",
        [
            "..KK..........KK..",
            "..KYK........KYK..",
            "..KYYK......KYYK..",
            "...KYYKKKKKKYYK...",
            "...KYYYYYYYYYYK...",
            "..KYYWYYYYYYWYYK..",
            "..KYYKYYYYYYKYYK..",
            "..KRRYYYYYYYYRRK..",
            "..KRRYYYKYYYYRRK..",
            "...KYYYYYYYYYYK...",
            "..KKYYYYYYYYYYK.YY",
            ".KDDKYYYYYYYYYKYYY",
            "...KDYYYYYYYYDK...",
            "....KKK....KKK....",
        ],
        [
            ".......KKKK.......",
            ".....KKAAAAKK.....",
            "....KAAAAAAAOK....",
            "....KAATAAATOK....",
            "....KAAAAAAAAK....",
            ".....KAAAAAAK...FL",
            "....KACCCCCAK..FGL",
            "...KAACCCCCAK..FGL",
            "...KAACCCCCAK...FK",
            "....KACCCCCAK...K.",
            "....KAAAAAAAK..K..",
            ".....KAAAAAAKK....",
            ".....KAAAAAAK.....",
            ".....KKK..KKK.....",
        ],
    ),
    (
        "RAICHU vs CHARIZARD",
        [
            ".KKO..........OKK.",
            ".KDDK........KDDK.",
            "..KDDK......KDDK..",
            "...KDDKKKKKKDDK...",
            "...KDDDDDDDDDDK...",
            "..KDDWDDDDDDWDDK..",
            "..KRRDDDDDDDDRRK..",
            "...KDDDDDDDDDDK...",
            "..KKDDDDDDDDDDK.YY",
            ".KYYKDDDDDDDDDKYYY",
            "..KKDCCCCCCCDDKYY.",
            "...KDCCCCCCCCDK...",
            "...KDDDDDDDDDDK...",
            "....KDDDDDDDDK....",
            "....KKK....KKK....",
        ],
        [
            ".....KK....KK.....",
            "....KOOOKKOOOK....",
            "...KOOOOOOOOOOK...",
            "TT.KOOTOOOOTOOK.TT",
            "TTTKOOOOOOOOOOKTTT",
            "TT.KOBBBBBBBBOK.TT",
            "T..KOOBBBBBBBOK..T",
            "...KOOBBBBBBBOK...",
            "....KOBBBBBBBOK.FL",
            "....KOOOOOOOOOKFGL",
            ".....KOOOOOOOK.FGL",
            ".....KOOOOOOOK..FK",
            ".....KOOOOOOOK..K.",
            ".....KOOOOOOOKK...",
            ".....KKK..KKK.....",
        ],
    ),
]
STOPS = [(0.0, (0, 229, 255)), (0.45, (255, 224, 0)), (0.8, (255, 109, 0)), (1.0, (255, 23, 68))]


def lerp(t):
    t = max(0.0, min(1.0, t))
    for i in range(len(STOPS) - 1):
        t0, c0, t1, c1 = *STOPS[i], *STOPS[i + 1]
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            return tuple(int(c0[j] + (c1[j] - c0[j]) * f) for j in range(3))
    return STOPS[-1][1]


def bar_str(ratio, w=None, cols=64):
    if w is None:
        w = max(16, cols - 28)
    n = int(round(max(0.0, min(1.0, ratio)) * w))
    return "".join(
        f"\x1b[38;2;{r};{g};{b}m\u2588\x1b[0m" if i < n else "\x1b[38;2;50;56;68m\u2591\x1b[0m"
        for i, (r, g, b) in enumerate(lerp(i / max(1, w - 1)) for i in range(w))
    )


def _build_forest(w: int, h: int, tick: int) -> list[list[str]]:
    cv = [["." for _ in range(w)] for _ in range(h)]
    for tx in (w * 0.05, w * 0.18, w * 0.35, w * 0.5, w * 0.65):
        for dy in range(3, h - 5):
            cv[dy][int(tx)] = "B"
        for ry, rad in [(0, 2), (1, 3), (2, 4), (3, 3)]:
            for dx in range(-rad, rad + 1):
                if 0 <= int(tx) + dx < w:
                    cv[ry][int(tx) + dx] = (
                        "S" if (dx + ry) % 3 == 0 else ("M" if (dx + ry) % 2 == 0 else "E")
                    )
    for x in range(w):
        cv[h - 5][x] = "S" if x % 4 == 0 else "M"
        cv[h - 4][x] = "M" if x % 3 == 0 else "E"
        cv[h - 3][x] = "P" if x % 5 == 0 else "N"
        cv[h - 2][x], cv[h - 1][x] = ("N" if x % 4 != 0 else "B"), "B"
    return cv


def _stamp(cv: list[list[str]], grid: list[str], x0: int, y0: int, flip: bool) -> None:
    for r_i, row in enumerate(grid):
        src = row[::-1] if flip else row
        for c_i, ch in enumerate(src):
            if ch != "." and 0 <= y0 + r_i < len(cv) and 0 <= x0 + c_i < len(cv[0]):
                cv[y0 + r_i][x0 + c_i] = ch


def _ko_pose(grid: list[str]) -> list[str]:
    flat = [r.strip(".") for r in grid if r.strip(".")]
    return ["." * 18] * (len(grid) - 3) + [
        "..R..RRRR..R......",
        "." + (flat[-3][:16] if len(flat) >= 3 else "KKKKKKKKKKKKKKKK"),
        "." + (flat[-2][:16] if len(flat) >= 2 else "KKKKKKKKKKKKKKKK"),
    ]


def arena_rows(
    tick: int, active: bool, evo_stage: int = 0, cols: int = 64
) -> tuple[list[str], str, tuple[int, int], str | None, bool]:
    stg = max(0, min(2, evo_stage))
    lbl, p_raw, c_raw = STAGES[stg]
    w, h = max(42, cols - 4), 20 + stg * 2
    cv = _build_forest(w, h, tick)
    rnd, ph = tick // 64, tick % 64
    assist_on = False
    duck = [
        ["." if ch == "." else (f"N_{ch}" if assist_on else f"B_{ch}") for ch in r]
        for r in DUCK_FRAMES[(tick // 2) % 2]
    ]
    dx0, dy0 = int((w - 10) * ((tick % 48) / 47.0)), 1 + (tick // 4) % 2
    for r_i, row in enumerate(duck):
        for c_i, ch in enumerate(row):
            if ch != "." and 0 <= dy0 + r_i < h and 0 <= dx0 + c_i < w:
                cv[dy0 + r_i][dx0 + c_i] = ch
    cameo_name, assist_on = None, False
    if True:
        c_name, c_atk, c_grid = CAMEOS[rnd % len(CAMEOS)]
        cameo_name, assist_on = c_name, (rnd % 2 == 0)
        prefixed = [
            ["." if ch == "." else (f"N_{ch}" if assist_on else f"B_{ch}") for ch in r]
            for r in c_grid
        ]
        cx_bg = int(w * 0.14) if assist_on else int((w - 10) * (ph / 63.0))
        cy_bg = (h - 3 - len(prefixed)) if assist_on else (h - 8 - len(prefixed))
        for r_i, row in enumerate(prefixed):
            for c_i, ch in enumerate(row):
                if ch != "." and 0 <= cy_bg + r_i < h and 0 <= cx_bg + c_i < w:
                    cv[cy_bg + r_i][cx_bg + c_i] = ch
        if assist_on and ph >= 24:
            ax = cx_bg + 10 + int(((ph - 24) / 39.0) * max(4, int(w * 0.60) - cx_bg - 10))
            for dx in range(-2, 3):
                if 0 <= ax + dx < w:
                    cv[cy_bg + 4][ax + dx] = f"N_{c_atk}"
    pika, char = [list(r) for r in p_raw], [list(r) for r in c_raw]
    fl_r = 4 if stg == 0 else (5 if stg == 1 else 8)
    char[fl_r][16], char[fl_r][17] = [("L", "F"), ("F", "L"), ("G", "L")][tick % 3]
    p_wins = sum(1 for r in range(rnd) if (r % 2 != 0) and ((r * 7 + 3) % 5 == 0))
    c_wins, p_win_cur = rnd - p_wins, (not assist_on) and ((rnd * 7 + 3) % 5 == 0)
    ko, beam = ph >= 54, 32 <= ph < 54
    spd = 0.26 if active else 0.18
    px = int(w * 0.04 + w * 0.26 * (0.5 + 0.5 * math.sin(tick * spd)))
    cx = int(w * 0.60 + w * 0.24 * (0.5 + 0.5 * math.cos(tick * (spd * 0.92))))
    jump = (
        4
        if (16 <= ph < 32 and ph % 4 in (1, 2))
        else (2 if (ko and p_win_cur and ph % 2 == 0) else 0)
    )
    c_jump = (
        3
        if (16 <= ph < 32 and ph % 4 in (2, 3))
        else (2 if (ko and not p_win_cur and ph % 2 == 0) else 0)
    )
    y_base = h - 3 - len(pika)
    if ph < 16 and ph % 2 == 0:
        for gx in range(max(0, px - 5), px):
            cv[y_base + len(pika) - 3][gx] = "L"
    _stamp(
        cv,
        _ko_pose(p_raw) if (ko and not p_win_cur) else ["".join(r) for r in pika],
        px,
        y_base - jump,
        False,
    )
    _stamp(
        cv,
        _ko_pose(c_raw) if (ko and p_win_cur) else ["".join(r) for r in char],
        cx,
        y_base - c_jump,
        False,
    )
    by = y_base + len(pika) // 2
    if beam or ko:
        clash = int(
            px
            + 18
            + (cx - px - 19)
            * (
                0.5
                + 0.22 * math.sin(ph * 0.5)
                + (0.28 if (ko and p_win_cur) else (-0.28 if ko else 0.0))
            )
        )
        for x in range(px + 17, min(w, clash + 1)):
            cv[by][x] = "T" if (x + tick) % 2 == 0 else "Y"
            if (x + tick) % 3 == 0:
                cv[by - 1][x] = "L"
        for x in range(max(0, clash), min(w, cx)):
            cv[by][x] = "F" if (x + tick) % 2 == 0 else "G"
            if (x + tick) % 3 == 0:
                cv[by - 1][x] = "L"
        for dx in range(
            -4 if (assist_on and (beam or ko)) else -3, 5 if (assist_on and (beam or ko)) else 4
        ):
            for dy in (-2, -1, 0, 1):
                if (
                    0 <= clash + dx < w
                    and 0 <= by + dy < h
                    and abs(dx) + abs(dy) <= (4 if ko else 3)
                ):
                    cv[by + dy][clash + dx] = (
                        "W" if dx == 0 else ("L" if (dx + tick) % 2 == 0 else "F")
                    )
    else:
        span = max(4, cx - px - 17)
        p_atk = (ph // 8) % 2 == 0
        bx = (
            (px + 17 + int(((ph % 8) / 7.0) * span))
            if p_atk
            else (cx - 1 - int(((ph % 8) / 7.0) * span))
        )
        for dx in range(-2, 3):
            if 0 <= bx + dx < w:
                cv[by][bx + dx] = ("W" if ph >= 16 else "T") if p_atk else "F"
    out = []
    for y in range(0, h, 2):
        ln = []
        for x in range(w):
            t, b = PAL.get(cv[y][x]), PAL.get(cv[y + 1][x])
            if t and b:
                ln.append(f"[38;2;{t[0]};{t[1]};{t[2]};48;2;{b[0]};{b[1]};{b[2]}m▀[0m")
            elif t:
                ln.append(f"[38;2;{t[0]};{t[1]};{t[2]}m▀[0m")
            elif b:
                ln.append(f"[38;2;{b[0]};{b[1]};{b[2]}m▄[0m")
            else:
                ln.append(" ")
        out.append("  " + "".join(ln))
    return out, lbl, (p_wins, c_wins), cameo_name, assist_on
