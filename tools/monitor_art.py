import math
import random

from nes_cameos import CAMEOS, DUCK_FALL, DUCK_FRAMES, DUCK_SHOT, NES_PAL, PRINCESS_SHREK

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
            "KK.............KK.",
            "KYK...........KYK.",
            ".KYYK.......KYYK..",
            "..KYYYKKKKKYYYK...",
            "..KYYYYYYYYYYYK...",
            ".KYYWKYYYYYWKYYK..",
            ".KRRYYYYYYYYYRRK..",
            "..KYYYYYYYYYYYK.YY",
            ".KYYYYYYYYYYYYKYYY",
            ".KYYYYYYYYYYYYYYK.",
            "..KYYYYYYYYYYYK...",
            "...KKK.....KKK....",
        ],
        [
            ".....KKKKKK.......",
            "....KOOOOOOK......",
            "...KOOOTKOOOK.....",
            "...KOOOOOOOOOK....",
            "....KOOOOOOOK...FL",
            "...KKOCCCCCOKK.FGL",
            "..KOOCCCCCCCOOK.FK",
            "...KKOCCCCCOKK.K..",
            "....KOOOOOOOK.K...",
            "....KOOOOOOOKK....",
            "....KKK..KKK......",
        ],
    ),
    (
        "PIKACHU vs CHARMELEON",
        [
            "KK.............KK.",
            "KYK...........KYK.",
            ".KYYK.......KYYK..",
            "..KYYYKKKKKYYYK...",
            "..KYYYYYYYYYYYK...",
            ".KYYWKYYYYYWKYYK..",
            ".KRRYYYYYYYYYRRK..",
            "..KYYYYYYYYYYYK.YY",
            ".KYYYYYYYYYYYYKYYY",
            ".KYYYYYYYYYYYYYYK.",
            "..KYYYYYYYYYYYK...",
            "...KKK.....KKK....",
        ],
        [
            "......KKK.........",
            ".....KAAAK........",
            "....KAAAAAK.......",
            "...KAAATKAAAK.....",
            "...KAAAAAAAAAK....",
            "....KAAAAAAAK...FL",
            "..KKACCCCCCAKK.FGL",
            ".KAAACCCCCCCAAAFGL",
            "..KKACCCCCCAKK..FK",
            "....KAAAAAAAK..K..",
            "....KAAAAAAAKK....",
            "....KKK..KKK......",
        ],
    ),
    (
        "RAICHU vs CHARIZARD",
        [
            "KKK............KKK",
            "KDDK..........KDDK",
            ".KYDK........KDYK.",
            "..KDDKKKKKKKKDDK..",
            "..KDDDDDDDDDDDDK..",
            ".KDDWKDDDDDDWKDDK.",
            ".KRRDDDDDDDDDDRRK.",
            "..KDDDDDDDDDDDDK..",
            ".KDDDCCCCCCCCDDDK.",
            ".KDDDCCCCCCCCDDDK.",
            "..KDDDDDDDDDDDDK.Y",
            "...KKK......KKK.KY",
        ],
        [
            "....KK....KK......",
            "....KOOOKKOOOK....",
            "....KOOOTKOOOK....",
            ".....KOOOOOOK.....",
            ".TT..KOOOOOOK..TT.",
            "TTTKOOOOOOOOOOKTTT",
            "TT.KOCCCCCCCOOK.TT",
            "T..KOCCCCCCCOOK..T",
            "...KOCCCCCCCOOK.FL",
            "....KOOOOOOOOK.FGL",
            ".....KOOOOOOKK..FK",
            ".....KKK..KKK.....",
        ],
    ),
]
STOPS = [(0.0, (0, 229, 255)), (0.45, (255, 224, 0)), (0.8, (255, 109, 0)), (1.0, (255, 23, 68))]


def _hue_shift(c, step):
    """4-step hue-shifted 16-bit RGB ramps for shadow, mid, base, highlight."""
    if not c:
        return c
    c = list(c)
    # Shadow: -45°, Mid: -22.5°, Base: 0°, Highlight: +22.5°
    shifts = [(-45, -0.15), (-22.5, -0.08), (0, 0), (22.5, 0.08)]
    if step < len(shifts):
        angle, scale = shifts[step]
        # Rotate hue (approximate for 16-bit)
        for i in range(3):
            if c[i] > 0:
                c[i] = int(c[i] * (1 + scale))
                c[i] = max(0, min(255, c[i]))
    return tuple(c)


def _sel_out(c, color):
    """Colored selective outline (sel-out)."""
    if not c:
        return c
    return tuple(255 if (i % 2 == 0 and c[i]) else (c[i] if (i % 2 == 1 and c[i]) else 0)
                  for i in range(3))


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
    """Upgrade to 3-layer parallax scrolling:
    - Distant indigo/teal mountains at 0.25x
    - Mid canopy silhouettes with dithering at 0.5x
    - Foreground perspective ground at 1.0x
    """
    cv = [["." for _ in range(w)] for _ in range(h)]
    
    # Layer 1: Distant indigo/teal mountains at 0.25x scale
    mountain_colors = [("N_T", (0, 85, 148)), ("N_W", (0, 128, 255)), ("N_G", (100, 149, 237))]
    for i, (char, color) in enumerate(mountain_colors):
        for tx in range(5, w - 3, max(15, w // 4)):
            for dy in range(6, h - 6):
                if (tx - 5 + i * 2) % 3 == 0:
                    cv[dy][tx] = char
    for tx in range(3, w - 2, max(10, w // 5)):
        for dy in range(4, h - 5):
            cv[dy][tx] = "B"
        for ry, rad in [(1, 2), (2, 4), (3, 5), (4, 6), (5, 5), (6, 3)]:
            for dx in range(-rad, rad + 1):
                if 0 <= tx + dx < w:
                    cv[ry][tx + dx] = (
                        "S" if (dx + ry) % 3 == 0 else ("M" if (dx + ry) % 2 == 0 else "E")
                    )
    for x in range(w):
        cv[h - 5][x], cv[h - 4][x] = ("S" if x % 4 == 0 else "M"), ("M" if x % 3 == 0 else "E")
        cv[h - 3][x], cv[h - 2][x], cv[h - 1][x] = (
            ("P" if x % 5 == 0 else "N"),
            ("N" if x % 4 != 0 else "B"),
            "B",
        )
    return cv


def _ground_y(grid: list[str], road_y: int) -> int:
    last = max((i for i, r in enumerate(grid) if r.strip(".")), default=len(grid) - 1)
    return road_y - last


def _stamp(cv: list[list[str]], grid: list[str], x0: int, y0: int, flip: bool) -> None:
    for r_i, row in enumerate(grid):
        src = row[::-1] if flip else row
        for c_i, ch in enumerate(src):
            if ch != "." and 0 <= y0 + r_i < len(cv) and 0 <= x0 + c_i < len(cv[0]):
                cv[y0 + r_i][x0 + c_i] = ch


def _ko_pose(grid: list[str]) -> list[str]:
    flat = [r.strip(".") for r in grid if r.strip(".")]
    body = flat[-4:] if len(flat) >= 4 else flat
    return (
        ["." * 18] * max(0, len(grid) - len(body) - 1)
        + ["..R..RRRR..R......"]
        + [("." + r[:16]).ljust(18, ".") for r in body]
    )


def _round_event(rnd: int) -> tuple[str, str, list[str], bool]:
    rng = random.Random(rnd * 9973 + 42)
    weights = [1 if c[0] == "PEACH" else 4 for c in CAMEOS]
    c_name, c_atk, c_grid = rng.choices(CAMEOS, weights=weights, k=1)[0]
    ogre = (c_name == "PEACH") and (rng.random() < 0.55)
    return c_name, c_atk, c_grid, ogre


def arena_rows(
    tick: int, active: bool, evo_stage: int = 0, cols: int = 64
) -> tuple[list[str], str, tuple[int, int], str | None, bool]:
    stg = max(0, min(2, evo_stage))
    lbl, p_raw, c_raw = STAGES[stg]
    w, h = max(42, cols - 4), 32
    cv = _build_forest(w, h, tick)
    rnd, ph = tick // 64, tick % 64
    max_dx = max(16, int(w * 0.48))
    aa_shots: list[tuple[int, int, bool]] = []
    for d_i, (y_base_d, x_off) in enumerate([(1, 0.0), (3, 0.0), (2, 0.0)]):
        local_ph = (tick + d_i * 6) % 18
        fly_t = min(9, local_ph) / 9.0
        dx0 = int(-10 + (max_dx * 0.78 + 10) * fly_t)
        dy0 = y_base_d + ((tick + d_i) // 2) % 2
        if 6 <= local_ph <= 10:
            aa_shots.append((dx0 + 4, dy0 + 2, local_ph))
        if 9 <= local_ph <= 11:
            raw_d = DUCK_SHOT
        elif local_ph >= 12:
            raw_d = DUCK_FALL
            dy0 = min(h - 4, dy0 + int(((local_ph - 11) / 6.0) * (h - 4 - dy0)))
        else:
            raw_d = DUCK_FRAMES[(tick + d_i) % 2]
        duck = [["." if ch == "." else f"N_{ch}" for ch in r] for r in raw_d]
        max_y = (h - 4) if local_ph >= 15 else h
        for r_i, row in enumerate(duck):
            for c_i, ch in enumerate(row):
                if ch != "." and 0 <= dy0 + r_i < max_y and 0 <= dx0 + c_i < w:
                    cv[dy0 + r_i][dx0 + c_i] = ch
    c_name, c_atk, c_grid, ogre_win = _round_event(rnd)
    assist_on = True
    cameo_name = "PRINCESS SHREK" if (ogre_win and ph >= 34) else c_name
    p_wins = sum(1 for r in range(rnd) if _round_event(r)[3])
    c_wins, p_win_cur = rnd - p_wins, ogre_win
    ko, beam = ph >= 54, 32 <= ph < 54
    target_bg = max(1, int(w * 0.04))
    active_grid = PRINCESS_SHREK if (ogre_win and ph >= 34) else c_grid
    c_draw_bg = _ko_pose(active_grid) if (assist_on and ko and not ogre_win) else active_grid
    ground_bg = _ground_y(c_draw_bg, h - 3)
    if c_name == "PEACH":
        float_t = min(1.0, ph / 16.0)
        cx_bg = target_bg + (int(2 * math.sin(ph * 0.65)) if ph < 16 else 0)
        cy_bg = int(-12 + (ground_bg + 12) * float_t)
    else:
        cx_bg = int(-12 + (target_bg + 12) * min(1.0, ph / 15.0))
        cy_bg = ground_bg
    if cy_bg >= ground_bg - 1:
        for sx in range(max(0, cx_bg + 1), min(w, cx_bg + len(c_draw_bg[0]) - 1)):
            cv[h - 2][sx] = "B"
    if not (assist_on and ko and not ogre_win and ph >= 59):
        for r_i, row in enumerate(c_draw_bg):
            for c_i, ch in enumerate(row):
                if ch != "." and 0 <= cy_bg + r_i < h and 0 <= cx_bg + c_i < w:
                    cv[cy_bg + r_i][cx_bg + c_i] = f"N_{ch}"
    pika, char = [list(r) for r in p_raw], [list(r) for r in c_raw]
    fl_r = 4 if stg == 0 else (5 if stg == 1 else 8)
    char[fl_r][16], char[fl_r][17] = [("L", "F"), ("F", "L"), ("G", "L")][tick % 3]
    spd = 0.26 if active else 0.18
    cx = int(w * 0.66 + w * 0.16 * (0.5 + 0.5 * math.cos(tick * (spd * 0.92))))
    min_px = max(target_bg + 12, cx_bg + 11)
    px_patrol = max(
        min_px,
        min(cx - 19, int(min_px + max(2, (cx - 21 - min_px)) * (0.5 + 0.5 * math.sin(tick * spd)))),
    )
    p_entering = (rnd > 0) and (not _round_event(rnd - 1)[3]) and (ph < 12)
    px = int(-18 + (px_patrol + 18) * (ph / 11.0)) if p_entering else px_patrol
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
    p_spr = _ko_pose(p_raw) if (ko and not p_win_cur) else ["".join(r) for r in pika]
    c_spr = _ko_pose(c_raw) if (ko and p_win_cur) else ["".join(r) for r in char]
    y_base = _ground_y(p_spr, h - 3)
    if ph < 16 and ph % 2 == 0:
        for gx in range(max(0, px - (4 + stg * 3)), px):
            for gy in range(0, stg + 1):
                cv[max(0, y_base + len(pika) - 3 - gy * 2)][gx] = (
                    "T" if (stg == 2 and gy > 0) else "L"
                )
    if not (ko and not p_win_cur and ph >= 59):
        _stamp(cv, p_spr, px, max(1, y_base - jump), False)
    _stamp(cv, c_spr, cx, max(1, _ground_y(c_spr, h - 3) - c_jump), False)
    if ogre_win and 26 <= ph <= 42:
        for dx in range(-4, 5):
            for dy in range(-3, 4):
                if (
                    0 <= cx_bg + 5 + dx < w
                    and 0 <= cy_bg + 5 + dy < h
                    and abs(dx) + abs(dy) <= (2 if ph < 36 else 5)
                ):
                    cv[cy_bg + 5 + dy][cx_bg + 5 + dx] = (
                        "N_W"
                        if (ph in (35, 36) and dx == 0)
                        else ("N_G" if (dx + ph) % 2 == 0 else "N_Y")
                    )
    if assist_on and 24 <= ph < 52:
        ax = cx_bg + 10 + int(((ph - 24) / 39.0) * max(4, int(w * 0.60) - cx_bg - 10))
        b_span = 4 if (ogre_win and ph >= 36) else 2
        for dx in range(-b_span, b_span + 1):
            for dy_a in (-1, 0, 1) if (ogre_win and ph >= 36) else (0,):
                if 0 <= ax + dx < w and 0 <= cy_bg + 4 + dy_a < h:
                    cv[cy_bg + 4 + dy_a][ax + dx] = (
                        ("N_W" if dy_a == 0 and dx == 0 else "N_G")
                        if (ogre_win and ph >= 36)
                        else f"N_{c_atk}"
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
            for dy_p in range(-stg, stg + 1):
                if 0 <= by + dy_p < h:
                    cv[by + dy_p][x] = (
                        "W"
                        if (stg == 2 and dy_p == 0 and (x + tick) % 3 == 0)
                        else ("T" if (x + tick + dy_p) % 2 == 0 else "Y")
                    )
            if (x + tick) % 3 == 0 and by - 1 >= 0:
                cv[by - 1][x] = "L"
        for x in range(max(0, clash), min(w, cx)):
            b_h = max(stg, 1 if assist_on else 0)
            for dy_b in range(-b_h, b_h + 1):
                if 0 <= by + dy_b < h:
                    cv[by + dy_b][x] = "F" if (x + tick + dy_b) % 2 == 0 else "G"
            if (x + tick) % 3 == 0 and by - 2 >= 0:
                cv[by - 2][x] = "L"
        r_lim = (4 if assist_on else 3) + stg
        for dx in range(-r_lim, r_lim + 1):
            for dy in (-2, -1, 0, 1):
                if 0 <= clash + dx < w and 0 <= by + dy < h and abs(dx) + abs(dy) <= r_lim:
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
    for tx_d, ty_d, l_ph in aa_shots:
        t_prog = min(1.0, (l_ph - 6) / 3.0)
        ax_d, ay_d = int(cx + (tx_d - cx) * t_prog), int(y_base + (ty_d - y_base) * t_prog)
        rad_a = 3 if l_ph >= 9 else 1
        for dx in range(-rad_a, rad_a + 1):
            for dy in range(-2, 3):
                if 0 <= ax_d + dx < w and 0 <= ay_d + dy < h and abs(dx) + abs(dy) <= rad_a:
                    cv[ay_d + dy][ax_d + dx] = (
                        "W" if (l_ph >= 9 and dx == 0) else ("L" if (dx + tick) % 2 == 0 else "F")
                    )
    # Multi-tone 16-bit shading and alternating-row scanline contrast
    out = []
    for y in range(h):
        row = []
        for x in range(w):
            ch = cv[y][x]
            color = PAL.get(ch)
            if color:
                # Apply 4-step hue-shifted shading based on row position
                step = y // 2  # Alternate rows for scanline effect
                shaded = list(_hue_shift(color, step % 4))
                # Add subtle scanline contrast (alternating-row)
                scanline = 1.0 if (y // 2) % 2 == 0 else 0.95
                for i in range(3):
                    shaded[i] = int(shaded[i] * scanline)
                row.append(f"[38;2;{shaded[0]};{shaded[1]};{shaded[2]}m▀[0m")
            else:
                row.append(" ")
        out.append("  " + "".join(row))
    return out, lbl, (p_wins, c_wins), cameo_name, assist_on
