import math
import random

PAL = {
    ".": None,
    "K": (28, 30, 38),
    "Y": (255, 224, 0),
    "D": (218, 165, 0),
    "R": (255, 38, 78),
    "W": (255, 255, 255),
    "O": (255, 109, 0),
    "B": (255, 214, 138),
    "T": (0, 229, 255),
    "F": (255, 23, 68),
    "G": (255, 158, 0),
    "L": (255, 245, 120),
}
PIKA = [
    ".KK..........KK.",
    ".KYK........KYK.",
    ".KYYK......KYYK.",
    "..KYYKKKKKKYYK..",
    "..KYYYYYYYYYYK..",
    ".KYYWYYYYYYWYYK.",
    ".KYYKYYYYYYKYYK.",
    ".KRRYYYYYYYYRRK.",
    ".KRRYYYKYYYYRRK.",
    "..KYYYYYYYYYYK..",
    "...KYYYYYYYYK...",
    "..KYYYYYYYYYYK..",
    "..KDYYYYYYYYDK..",
    "..KDYYYYYYYYDK..",
    "...KYYYYYYYYK...",
    "....KKK..KKK....",
]
CHAR = [
    "....KKKKKK......",
    "...KOOOOOOK.....",
    "..KOOOOOOOOK....",
    "..KOOTOOOOTOK...",
    "..KOOOOOOOOOK...",
    "...KOOOOOOOK....",
    "....KOOOOOK..FL.",
    "...KOBBBBOK.FGL.",
    "..KOOBBBBOK.FGL.",
    "..KOOBBBBOK..FK.",
    "...KOBBBBOK..K..",
    "...KOOOOOOK.K...",
    "....KOOOOOKK....",
    "....KOOOOOK.....",
    "....KOOOOOK.....",
    ".....KK.KK......",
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


def bar_str(ratio, w=22):
    n = int(round(max(0.0, min(1.0, ratio)) * w))
    return "".join(
        f"\x1b[38;2;{r};{g};{b}m\u2588\x1b[0m" if i < n else "\x1b[38;2;50;56;68m\u2591\x1b[0m"
        for i, (r, g, b) in enumerate(lerp(i / max(1, w - 1)) for i in range(w))
    )


def sprite(grid, phase, is_char, active):
    rows = [list(r) for r in grid]
    if is_char:
        rows[6][13], rows[6][14], rows[7][12] = [("L", "F", "G"), ("F", "L", "F"), ("G", "L", "L")][
            phase % 3
        ]
    elif active and phase % 2 == 1:
        rows[7][0], rows[8][0], rows[7][15], rows[8][15] = "T", "L", "L", "T"
    out = []
    for y in range(0, len(rows), 2):
        ln = []
        for x in range(len(rows[0])):
            t, b = PAL.get(rows[y][x]), PAL.get(rows[y + 1][x])
            if t and b:
                ln.append(f"\x1b[38;2;{t[0]};{t[1]};{t[2]};48;2;{b[0]};{b[1]};{b[2]}m\u2580\x1b[0m")
            elif t:
                ln.append(f"\x1b[38;2;{t[0]};{t[1]};{t[2]}m\u2580\x1b[0m")
            elif b:
                ln.append(f"\x1b[38;2;{b[0]};{b[1]};{b[2]}m\u2584\x1b[0m")
            else:
                ln.append(" ")
        out.append("".join(ln))
    return out


def arena_rows(tick, active):
    p, c = sprite(PIKA, tick, False, active), sprite(CHAR, tick, True, active)
    en = 0.85 if active else (0.18 + 0.08 * math.sin(tick * 0.25))
    hs = [
        min(
            1.0,
            en
            * (
                0.45 * (0.5 + 0.5 * math.sin(tick * (0.55 if active else 0.18) + b * 0.55))
                + 0.55 * (random.uniform(0.15, 1.0) if active else 0.25)
            ),
        )
        for b in range(16)
    ]
    eq = [
        "".join(
            f"\x1b[38;2;{cr};{cg};{cb}m\u2588\x1b[0m"
            if h > (3 - r) / 4 + 0.12
            else (
                f"\x1b[38;2;{cr};{cg};{cb}m\u2584\x1b[0m"
                if h > (3 - r) / 4
                else "\x1b[38;2;40;44;54m\u00b7\x1b[0m"
            )
            for b, h in enumerate(hs)
            for cr, cg, cb in [lerp(b / 15)]
        )
        for r in range(4)
    ]
    bp, bc = (1 if active and tick % 2 == 1 else 0), (1 if active and tick % 2 == 0 else 0)
    return [
        f"   {p[i - bp] if 0 <= i - bp < 8 else ' ' * 16}{f'  {eq[i - 2]}  ' if 2 <= i <= 5 else ' ' * 20}{c[i - bc] if 0 <= i - bc < 8 else ' ' * 16}"  # noqa: E501
        for i in range(8)
    ]
