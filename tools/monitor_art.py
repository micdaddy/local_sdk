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
        for dy in range(4, h - 5):
            cv[dy][int(tx)] = "B"
        for ry, rad in [(1, 2), (2, 4), (3, 5), (4, 4), (5, 3)]:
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
    w, h = max(42, cols - 4), 24 + stg * 2
    cv = _build_forest(w, h, tick)
    rnd, ph = tick // 64, tick % 64
    assist_on = False
    duck = [["." if ch == "." else f"N_{ch}" for ch in r] for r in DUCK_FRAMES[(tick // 2) % 2]]
    dx0, dy0 = int((w - 10) * ((tick % 48) / 47.0)), 1 + (tick // 4) % 2
    for r_i, row in enumerate(duck):
        for c_i, ch in enumerate(row):
            if ch != "." and 0 <= dy0 + r_i < h and 0 <= dx0 + c_i < w:
                cv[dy0 + r_i][dx0 + c_i] = ch
    cameo_name, assist_on = None, False
    if True:
        c_name, c_atk, c_grid = CAMEOS[rnd % len(CAMEOS)]
        cameo_name, assist_on = c_name, (rnd % 2 == 0)
        cx_bg = int(w * 0.14) if assist_on else int((w - 10) * (ph / 63.0))
        cy_bg = (h - 3 - len(c_grid)) if assist_on else (h - 7 - len(c_grid))
        prefixed = [["." if ch == "." else f"N_{ch}" for ch in r] for r in c_grid]
        for r_i, row in enumerate(prefixed):
            for c_i, ch in enumerate(row):
                if ch != "." and 0 <= cy_bg + r_i < h and 0 <= cx_bg + c_i < w:
                    cv[cy_bg + r_i][cx_bg + c_i] = ch
        if assist_on and 24 <= ph < 46:
            ax = cx_bg + 10 + int(((ph - 24) / 39.0) * max(4, int(w * 0.60) - cx_bg - 10))
            for dx in range(-2, 3):
                if 0 <= ax + dx < w:
                    cv[cy_bg + 4][ax + dx] = f"N_{c_atk}"
    if ph % 16 in range(5, 11):
        t_prog = (ph % 16 - 5) / 5.0
        ax_d, ay_d = int(cx - (cx - w * 0.25) * t_prog), int(y_base - (y_base - 2) * t_prog)
        for dx in range(-2, 3):
            for dy in (-1, 0, 1):
                if (
                    0 <= ax_d + dx < w
                    and 0 <= ay_d + dy < h
                    and abs(dx) + abs(dy) <= (3 if t_prog > 0.75 else 1)
                ):
                    cv[ay_d + dy][ax_d + dx] = (
                        "W"
                        if (t_prog > 0.75 and dx == 0)
                        else ("L" if (dx + tick) % 2 == 0 else "F")
                    )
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
