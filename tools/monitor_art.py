import math

PAL = {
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
        "PICHU vs CHARMANDER",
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
                        "S"
                        if (dx + ry + tick // 6) % 3 == 0
                        else ("M" if (dx + ry) % 2 == 0 else "E")
                    )
    for x in range(w):
        cv[h - 5][x] = "S" if (x + tick // 4) % 4 == 0 else "M"
        cv[h - 4][x] = "M" if x % 3 == 0 else "E"
        cv[h - 3][x] = "P" if (x + tick // 3) % 5 == 0 else "N"
        cv[h - 2][x], cv[h - 1][x] = ("N" if x % 4 != 0 else "B"), "B"
    return cv


def _stamp(cv: list[list[str]], grid: list[str], x0: int, y0: int, flip: bool) -> None:
    for r_i, row in enumerate(grid):
        src = row[::-1] if flip else row
        for c_i, ch in enumerate(src):
            if ch != "." and 0 <= y0 + r_i < len(cv) and 0 <= x0 + c_i < len(cv[0]):
                cv[y0 + r_i][x0 + c_i] = ch


def arena_rows(
    tick: int, active: bool, evo_stage: int = 0, cols: int = 64
) -> tuple[list[str], str]:
    stg = max(0, min(2, evo_stage))
    lbl, p_raw, c_raw = STAGES[stg]
    w = max(42, cols - 4)
    h = 16 + stg * 2
    cv = _build_forest(w, h, tick)
    pika, char = [list(r) for r in p_raw], [list(r) for r in c_raw]
    fl_r = 4 if stg == 0 else (5 if stg == 1 else 8)
    char[fl_r][int(w * 0.28)], char[fl_r][int(w * 0.32)] = [("L", "F"), ("F", "L"), ("G", "L")][
        tick % 3
    ]
    px = int(w * 0.05 + 0.08 * w * (0.5 + 0.5 * math.sin(tick * (0.14 if active else 0.05))))
    cx = int(w * 0.35 - 0.08 * w * (0.5 + 0.5 * math.cos(tick * (0.12 if active else 0.045))))
    y_base = h - 3 - len(pika)
    _stamp(
        cv,
        ["".join(r) for r in pika],
        px,
        y_base - (1 if active and tick % 3 == 1 else 0),
        math.cos(tick * (0.14 if active else 0.05)) < 0,
    )
    _stamp(
        cv,
        ["".join(r) for r in char],
        cx,
        y_base - (1 if active and tick % 3 == 2 else 0),
        math.sin(tick * (0.12 if active else 0.045)) > 0,
    )
    if active:
        span = max(4, cx - px - 17)
        bx = (
            (px + 17 + int(((tick % 10) / 9.0) * span))
            if (tick // 10) % 2 == 0
            else (cx - 1 - int(((tick % 10) / 9.0) * span))
        )
        for dx in range(-2, 3):
            if 0 <= bx + dx < w:
                cv[y_base + 5][bx + dx] = "T" if (tick // 10) % 2 == 0 else "F"
    out = []
    for y in range(0, h, 2):
        ln = []
        for x in range(w):
            t = PAL.get(cv[y][x])
            b = PAL.get(cv[y + 1][x])
            if t and b:
                ln.append(f"\x1b[38;2;{t[0]};{t[1]};{t[2]};48;2;{b[0]};{b[1]};{b[2]}m\u2580\x1b[0m")
            elif t:
                ln.append(f"\x1b[38;2;{t[0]};{t[1]};{t[2]}m\u2580\x1b[0m")
            elif b:
                ln.append(f"\x1b[38;2;{b[0]};{b[1]};{b[2]}m\u2584\x1b[0m")
            else:
                ln.append(" ")
        out.append("  " + "".join(ln))
    return out, lbl
