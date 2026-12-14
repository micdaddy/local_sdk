import math
import random
import re as _re

from nes_cameos import CAMEOS, DUCK_FALL, DUCK_FRAMES, DUCK_SHOT, NES_PAL, PRINCESS_SHREK

PAL = {
    **{f"N_{k}": v for k, v in NES_PAL.items()},
    ".": None,
    "K": (24, 28, 44),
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
    "E": (18, 68, 34),
    "M": (32, 108, 52),
    "S": (64, 152, 62),
    "B": (110, 72, 42),
    "N": (146, 100, 62),
    "P": (178, 132, 86),
}
STAGES = [
    (
        "PIKACHU vs CHARMANDER",
        [
            "KK.................KK...",
            "KYK...............KYK...",
            "KLYK.............KYLK...",
            ".KLYK...........KYYDK...",
            "..KLYKKKKKKKKKKKYYDK....",
            "..KLLLLYYYYYYYYYYYDK....",
            ".KLLLYYYYYYYYYYYYYDDK...",
            ".KLLWKYYYYYYYYYWKYYDK...",
            ".KLLKKYYYYYYYYYKKYYDK...",
            ".KRRLLYYYYYYYYYYYDRRK...",
            ".KRRLLYYYYYYYYYYYDRRK.LL",
            "..KLLYYYYYYYYYYYYDDK.LYY",
            "..KLLYYYYYYYYYYYYDK.LYYK",
            ".KLLYYYYYYYYYYYYDDKLYYK.",
            ".KLLYYYYYYYYYYYYDDYYDK..",
            "..KYYYYYYYYYYYYYDDDDK...",
            "..KDDDDDDDDDDDDDDDDK....",
            "...KKKK........KKKK.....",
        ],
        [
            ".......KKKKKKK..........",
            "......KGGGGGGOK.........",
            ".....KGGOOOOOOOK........",
            "....KGGOOTWKOOOOK.......",
            "....KGGOOKKKOOOOK.......",
            "....KGOOOOOOOOOADK......",
            ".....KOOOOOOOOADK....FL.",
            "....KKOOCCCCCCADKK..FGLL",
            "...KGOOCCCCCCCCADOK.FGFL",
            "..KGOOCCCCCCCCCCADOK.FK.",
            "...KKOOCCCCCCCCADKK.KK..",
            "....KOOOCCCCCCADOK.KK...",
            "....KOOOOOOOOAADK.KK....",
            ".....KOOOOOOAAADKK......",
            ".....KAAAAAAADDDK.......",
            "......KDDDDDDDDK........",
            "......KKKK..KKKK........",
            "........................",
        ],
    ),
    (
        "PIKACHU vs CHARMELEON",
        [
            "KK.................KK...",
            "KYK...............KYK...",
            "KLYK.............KYLK...",
            ".KLYK...........KYYDK...",
            "..KLYKKKKKKKKKKKYYDK....",
            "..KLLLLYYYYYYYYYYYDK....",
            ".KLLLYYYYYYYYYYYYYDDK...",
            ".KLLWKYYYYYYYYYWKYYDK...",
            ".KLLKKYYYYYYYYYKKYYDK...",
            ".KRRLLYYYYYYYYYYYDRRK...",
            ".KRRLLYYYYYYYYYYYDRRK.LL",
            "..KLLYYYYYYYYYYYYDDK.LYY",
            "..KLLYYYYYYYYYYYYDK.LYYK",
            ".KLLYYYYYYYYYYYYDDKLYYK.",
            ".KLLYYYYYYYYYYYYDDYYDK..",
            "..KYYYYYYYYYYYYYDDDDK...",
            "..KDDDDDDDDDDDDDDDDK....",
            "...KKKK........KKKK.....",
        ],
        [
            "........KKKK............",
            ".......KOOOOK...........",
            "......KOOAAAAK..........",
            ".....KOOAAAAAAK.........",
            "....KOOATWKAAAAK........",
            "....KOOAKKKAAAAAK.......",
            "....KOOAAAAAAAADK....FL.",
            "...KKOACCCCCCCADKK..FGLL",
            "..KOOACCCCCCCCCADAK.FGFL",
            ".KOOACCCCCCCCCCCADAK.FK.",
            "..KKOACCCCCCCCCADKK.KK..",
            "...KOOACCCCCCCADAK.KK...",
            "....KOOAAAAAAADAK.KK....",
            ".....KAAAAAAADDDKK......",
            ".....KDDDDDDDDDDK.......",
            "......KKKK..KKKK........",
            "........................",
            "........................",
        ],
    ),
    (
        "RAICHU vs CHARIZARD",
        [
            "KKK...............KKK...",
            "KDDK.............KDDK...",
            ".KDDK...........KDDK....",
            "..KLYK.........KDYK.....",
            "..KLLKKKKKKKKKKKDDK.....",
            ".KLLLGGGGGGGGGGGGDDK....",
            ".KLLWKGGGGGGGGGWKDDK....",
            ".KLLKKGGGGGGGGGKKDDK....",
            ".KRRLLGGGGGGGGGGDRRK....",
            ".KRRLLGGGGGGGGGGDRRK....",
            "..KLLGGGGGGGGGGGGDDK....",
            ".KGGLLCCCCCCCCCCCDDDK...",
            ".KGGGCCCCCCCCCCCCDDDK...",
            ".KGGGCCCCCCCCCCCCDDDK...",
            "..KGGGGGGGGGGGGGGDDK..LL",
            "..KDDDDDDDDDDDDDDDDK.KLY",
            "...KKKK........KKKK..KK.",
            "........................",
        ],
        [
            ".....KKK.....KKK........",
            ".....KGGOK.KGOOOK.......",
            ".....KGGOOKKGOOOOK......",
            ".....KGGOOTWKOOOOK......",
            "......KGGOOKKOOOK.......",
            ".TTT...KGOOOOOADK...TTT.",
            "TTTTT.KGOOOOOOOADK.TTTTT",
            "TT.TTKGOCCCCCCCCADKTT.TT",
            "T..T.KGOCCCCCCCCADK.T..T",
            ".....KGOCCCCCCCCADK..FL.",
            ".....KOOCCCCCCCCADK.FGLL",
            "......KOOCCCCCCADOK.FGFL",
            "......KOOOOOOAAADK..FK..",
            ".......KAAAAAAADKK.KK...",
            ".......KDDDDDDDDK.KK....",
            ".......KKKK..KKKK.......",
            "........................",
            "........................",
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
    return tuple(
        255 if (i % 2 == 0 and c[i]) else (c[i] if (i % 2 == 1 and c[i]) else 0) for i in range(3)
    )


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
    cloud_shapes = [
        [
            ".......WWWWWWWWWW...........",
            "....WWWWWWWWWWWWWWWW..WWWWW.",
            "..WWWWWWWWWWWWWWWWWWWWWWWWWW",
            ".WWWWWWWWWWWWWWWWWWWWWWWWTTT",
            "WWWWWWWWWWWWWWWWWWWWWWTTTTTT",
            ".TTTTTTTTTTTTTTTTTTTTTTTTTT.",
            "...UUUUUUUUUUUUUUUUUUUUUU...",
            "......UUUUUUUUUUUUUUUU......",
        ],
        [
            ".....WWWWWWW....WWWWWW......",
            "..WWWWWWWWWWWW.WWWWWWWWWW...",
            ".WWWWWWWWWWWWWWWWWWWWWWWWW..",
            "WWWWWWWWWWWWWWWWWWWWWWWWTTT.",
            ".TTTTTTTTTTTTTTTTTTTTTTTTTT.",
            "..UUUUUUUUUUUUUUUUUUUUUUUU..",
            ".....UUUUUUUUUUUUUUUUUU.....",
        ],
    ]
    sky_h = max(12, h - 22)
    for idx in range(2):
        shp = cloud_shapes[idx % len(cloud_shapes)]
        spd_div = 4 + idx * 2
        x_off = int(idx * (w * 0.54)) + 4
        cy = idx * 3
        span = w + 40
        cx = (x_off + (tick // spd_div)) % span - 20
        for ry, crow in enumerate(shp):
            for rx, ch in enumerate(crow):
                if ch != "." and 0 <= cx + rx < w and 0 <= cy + ry < sky_h:
                    cv[cy + ry][cx + rx] = f"N_{ch}"
    base_y = h - 6
    m_scroll = tick // 4
    for px0, ph in [
        (int(w * 0.14), 14),
        (int(w * 0.44), 17),
        (int(w * 0.76), 15),
        (int(w * 0.96), 12),
    ]:
        pk_x = (px0 - m_scroll) % (w + 34) - 17
        for dy in range(ph):
            y = base_y - ph + dy
            if y < 2:
                continue
            for dx in range(-dy, dy + 1):
                x = pk_x + dx
                if 0 <= x < w:
                    if dy <= 3 and abs(dx) <= dy:
                        cv[y][x] = "N_W" if dx <= 0 else "N_T"
                    elif dx < -1:
                        cv[y][x] = "N_T"
                    elif dx in (-1, 0):
                        cv[y][x] = "N_W" if (dy % 3 == 0) else "N_T"
                    else:
                        cv[y][x] = "N_U"
    t_scroll = tick // 2
    step = max(15, w // 6)
    for idx, tx0 in enumerate(range(5, w + step, step)):
        tx = (tx0 - t_scroll) % (w + step) - (step // 2)
        th = 5 + (idx % 3)
        for dy in range(1, th + 1):
            y = base_y - dy
            if 0 <= y < h:
                for bx, bcol in [(-1, "B"), (0, "N"), (1, "P")]:
                    if 0 <= tx + bx < w:
                        cv[y][tx + bx] = bcol
        crown_y = base_y - th
        layers = [(-8, 1), (-7, 3), (-6, 5), (-5, 6), (-4, 7), (-3, 8), (-2, 7), (-1, 6), (0, 4)]
        for ry, rad in layers:
            y = crown_y + ry
            if y < 1 or y >= base_y:
                continue
            for dx in range(-rad, rad + 1):
                x = tx + dx
                if 0 <= x < w:
                    if ry <= -5 and dx <= 0:
                        cv[y][x] = "S"
                    elif dx < -1 or (ry <= -3 and dx <= 1):
                        cv[y][x] = "M"
                    else:
                        cv[y][x] = "E"
        fx = tx + 5
        if 0 <= fx < w and base_y - 1 >= 0:
            cv[base_y - 1][fx] = "R" if idx % 2 == 0 else "Y"
    for x in range(w):
        wx = x + tick
        cv[h - 6][x] = "S" if wx % 3 != 0 else "M"
        cv[h - 5][x] = "M" if (wx // 2) % 2 == 0 else "E"
        cv[h - 4][x] = "S" if (wx // 3) % 2 == 0 else "M"
        cv[h - 3][x] = "N_W" if wx % 7 == 0 else ("N_T" if (wx // 2) % 3 == 0 else "N_U")
        cv[h - 2][x] = "P" if wx % 4 == 0 else "N"
        cv[h - 1][x] = "N" if wx % 3 != 0 else "B"
    return cv


def _ground_y(grid: list[str], road_y: int) -> int:
    last = max((i for i, r in enumerate(grid) if r.strip(".")), default=len(grid) - 1)
    return (road_y - last) & ~1


def _outline_sprite(grid: list[str], ink: str = "K") -> list[str]:
    if any(ink in r for r in grid):
        return grid
    h, w = len(grid), max((len(r) for r in grid), default=0)
    pad = [r.ljust(w, ".") for r in grid]
    out = [list(r) for r in pad]
    for y in range(h):
        for x in range(w):
            if pad[y][x] != ".":
                continue
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and pad[ny][nx] not in (".", ink):
                    out[y][x] = ink
                    break
    return ["".join(r) for r in out]


def _shade_sprite_px(
    grid: list[str], c_i: int, r_i: int, base: tuple[int, int, int], is_outline: bool
) -> tuple[int, int, int]:
    sh, sw = max(1, len(grid)), max(1, len(grid[0]))
    nx = ((c_i + 0.5) / sw - 0.5) * 2.0
    ny = ((r_i + 0.5) / sh - 0.5) * 2.0
    nz = math.sqrt(max(0.08, 1.0 - min(0.92, nx * nx * 0.72 + ny * ny * 0.72)))
    ndotl = max(0.0, -0.58 * nx - 0.64 * ny + 0.50 * nz)
    spec = (ndotl**5) * 0.55
    bounce = max(0.0, ny) * 0.16
    r, g, b = base
    if is_outline:
        # Tint outline with neighboring interior pixel color for 32-bit anti-aliased edge
        nbr = None
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ny_i, nx_i = r_i + dy, c_i + dx
                if 0 <= ny_i < sh and 0 <= nx_i < sw:
                    ch2 = grid[ny_i][nx_i]
                    if ch2 not in (".", "K") and PAL.get(ch2):
                        nbr = PAL[ch2]
                        break
            if nbr:
                break
        if nbr:
            r = int(r * 0.65 + nbr[0] * 0.22)
            g = int(g * 0.65 + nbr[1] * 0.22)
            b = int(b * 0.65 + nbr[2] * 0.22)
        return (min(255, r), min(255, g), min(255, b))
    lit = 0.76 + 0.44 * ndotl
    r = min(255, max(0, int(r * lit + 255 * spec + 18 * bounce)))
    g = min(255, max(0, int(g * lit + 248 * spec + 34 * bounce)))
    b = min(255, max(0, int(b * lit + 230 * spec + 14 * bounce)))
    return (r, g, b)


def _stamp(
    cv: list[list[str]],
    grid: list[str],
    x0: int,
    y0: int,
    flip: bool,
    rgb_buf: dict[tuple[int, int], tuple[int, int, int]] | None = None,
    prefix: str = "",
) -> None:
    for r_i, row in enumerate(grid):
        src_r = row[::-1] if flip else row
        for c_i, ch in enumerate(src_r):
            if ch != "." and 0 <= y0 + r_i < len(cv) and 0 <= x0 + c_i < len(cv[0]):
                code = f"{prefix}{ch}"
                cv[y0 + r_i][x0 + c_i] = code
                if rgb_buf is not None and PAL.get(code):
                    rgb_buf[(x0 + c_i, y0 + r_i)] = _shade_sprite_px(
                        grid, c_i, r_i, PAL[code], ch == "K"
                    )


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
    tick: int, active: bool, evo_stage: int = 0, cols: int = 64, art_rows: int = 16
) -> tuple[list[str], str, tuple[int, int], str | None, bool]:
    stg = max(0, min(2, evo_stage))
    lbl, p_raw, c_raw = STAGES[stg]
    w, h = max(64, cols - 4), max(36, art_rows * 2)
    cv = _build_forest(w, h, tick)
    spr32: dict[tuple[int, int], tuple[int, int, int]] = {}
    rnd, ph = tick // 64, tick % 64
    aa_shots: list[tuple[int, int, int, int]] = []
    sky_max = max(8, h - 18)
    for d_i in range(3):
        drng = random.Random(rnd * 131 + d_i * 37)
        period = drng.randint(18, 26)
        delay = drng.randint(0, 12)
        local_ph = (tick + delay) % period
        go_left = drng.choice([False, True])
        pattern = drng.choice(["wave", "swoop", "glide"])
        y_start = drng.randint(2, max(4, sky_max - 6))
        fly_t = min(1.0, local_ph / max(1.0, period * 0.62))
        span_x = w + 16
        dx0 = int((w + 2 - span_x * fly_t) if go_left else (-14 + span_x * fly_t))
        if pattern == "wave":
            dy_off = int(round(3.0 * math.sin(fly_t * math.pi * 2.0)))
        elif pattern == "swoop":
            dy_off = int(round(5.0 * math.sin(fly_t * math.pi)))
        else:
            dy_off = int(round((fly_t - 0.5) * 4.0))
        dy0 = max(2, min(sky_max, y_start + dy_off)) & ~1
        shot_start = int(period * 0.52)
        fall_start = int(period * 0.68)
        if active:
            if shot_start - 4 <= local_ph <= shot_start + 2:
                aa_shots.append((dx0 + 10, dy0 + 4, local_ph, shot_start))
            if shot_start <= local_ph < fall_start:
                raw_d = DUCK_SHOT
            elif local_ph >= fall_start:
                raw_d = DUCK_FALL
                fall_f = (local_ph - fall_start) / max(1.0, period - fall_start)
                dy0 = min(h - 8, dy0 + int(fall_f * (h - 8 - dy0))) & ~1
            else:
                raw_d = DUCK_FRAMES[(tick + d_i) % len(DUCK_FRAMES)]
            if go_left and local_ph < shot_start:
                raw_d = [r[::-1] for r in raw_d]
        else:
            raw_d = DUCK_FRAMES[(tick + d_i) % len(DUCK_FRAMES)]
            if go_left:
                raw_d = [r[::-1] for r in raw_d]
        max_y = (h - 5) if (active and local_ph >= fall_start) else h
        duck_raw = _outline_sprite(raw_d, "K")
        for r_i, row in enumerate(duck_raw):
            for c_i, ch in enumerate(row):
                if ch != "." and 0 <= dy0 + r_i < max_y and 0 <= dx0 + c_i < w:
                    code = f"N_{ch}"
                    cv[dy0 + r_i][dx0 + c_i] = code
                    if PAL.get(code):
                        spr32[(dx0 + c_i, dy0 + r_i)] = _shade_sprite_px(
                            duck_raw, c_i, r_i, PAL[code], ch == "K"
                        )
    c_name, c_atk, c_grid, ogre_win = _round_event(rnd)
    assist_on = True
    cameo_name = "PRINCESS SHREK" if (ogre_win and ph >= 34) else c_name
    p_wins = sum(1 for r in range(rnd) if _round_event(r)[3])
    c_wins, p_win_cur = rnd - p_wins, ogre_win
    ko, beam = ph >= 54, 32 <= ph < 54
    target_bg = max(1, int(w * 0.04))
    active_grid = PRINCESS_SHREK if (ogre_win and ph >= 34) else c_grid
    c_draw_bg = _outline_sprite(active_grid, "K")
    ground_bg = _ground_y(c_draw_bg, h - 3)
    if c_name == "PEACH":
        float_t = min(1.0, ph / 16.0)
        cx_bg = target_bg + (int(2 * math.sin(ph * 0.65)) if ph < 16 else 0)
        cy_bg = int(-12 + (ground_bg + 12) * float_t) & ~1
    else:
        cx_bg = int(-12 + (target_bg + 12) * min(1.0, ph / 15.0))
        cy_bg = ground_bg
    if cy_bg >= ground_bg - 1:
        for sx in range(max(0, cx_bg + 1), min(w, cx_bg + len(c_draw_bg[0]) - 1)):
            cv[h - 2][sx] = "B"
    if not (active and assist_on and ko and not ogre_win):
        _stamp(cv, c_draw_bg, cx_bg, cy_bg, False, spr32, "N_")
    pika, char = [list(r) for r in p_raw], [list(r) for r in c_raw]
    fl_r = 6 if stg in (0, 1) else 9
    char[fl_r][21], char[fl_r][22] = [("L", "F"), ("F", "L"), ("G", "L")][tick % 3]
    spd = 0.26 if active else 0.18
    cx_patrol = min(w - 25, int(w * 0.62 + w * 0.12 * (0.5 + 0.5 * math.cos(tick * (spd * 0.92)))))
    c_entering = active and (rnd > 0) and _round_event(rnd - 1)[3] and (ph < 14)
    c_ko_gone = active and ko and p_win_cur
    cx = int((w + 2) - ((w + 2) - cx_patrol) * (ph / 13.0)) if c_entering else cx_patrol
    min_px = max(target_bg + 18, cx_bg + 17)
    px_patrol = max(
        min_px,
        min(
            cx_patrol - 26,
            int(min_px + max(2, (cx_patrol - 28 - min_px)) * (0.5 + 0.5 * math.sin(tick * spd))),
        ),
    )
    p_entering = active and (rnd > 0) and (not _round_event(rnd - 1)[3]) and (ph < 14)
    p_ko_gone = active and ko and (not p_win_cur)
    px = int(-24 + (min_px + 24) * (ph / 13.0)) if p_entering else px_patrol
    jump = (
        0
        if (p_entering or p_ko_gone)
        else (
            4
            if (16 <= ph < 32 and ph % 4 in (1, 2))
            else (2 if (ko and p_win_cur and ph % 2 == 0) else 0)
        )
    )
    c_jump = (
        0
        if (c_entering or c_ko_gone)
        else (
            3
            if (16 <= ph < 32 and ph % 4 in (2, 3))
            else (2 if (ko and not p_win_cur and ph % 2 == 0) else 0)
        )
    )
    p_spr = _outline_sprite(["".join(r) for r in pika], "K")
    c_spr = _outline_sprite(["".join(r) for r in char], "K")
    y_base = _ground_y(p_spr, h - 3)
    if ph < 16 and ph % 2 == 0:
        for gx in range(max(0, px - (4 + stg * 3)), px):
            for gy in range(0, stg + 1):
                cv[max(0, y_base + len(pika) - 3 - gy * 2)][gx] = (
                    "T" if (stg == 2 and gy > 0) else "L"
                )
    if not active:
        f_jump_p = 2 if (tick % 10 in (1, 2)) else 0
        f_jump_c = 2 if ((tick + 5) % 10 in (1, 2)) else 0
        f_px = max(min_px, int(w * 0.30 + 3 * math.sin(tick * 0.14)))
        f_cx = min(w - 25, max(f_px + 26, int(w * 0.56 + 3 * math.cos(tick * 0.14))))
        _stamp(cv, p_spr, f_px, max(2, (y_base - f_jump_p) & ~1), False, spr32)
        _stamp(cv, c_spr, f_cx, max(2, (_ground_y(c_spr, h - 3) - f_jump_c) & ~1), False, spr32)
        heart = [".R.R.", "RRRRR", ".RRR.", "..R.."]
        hx = (f_px + f_cx + 20) // 2 + int(2 * math.sin(tick * 0.25))
        hy = max(4, y_base - 8 - (tick % 6)) & ~1
        for ry, hrow in enumerate(heart):
            for rx, ch in enumerate(hrow):
                if ch != "." and 0 <= hy + ry < h and 0 <= hx + rx < w:
                    cv[hy + ry][hx + rx] = "R" if (ry + rx) % 2 == 0 else "N_M"
        for idx_s, (sx_off, sy_off, scol) in enumerate(
            [(f_px + 8, y_base - 6, "L"), (f_cx + 10, y_base - 7, "T"), (cx_bg + 8, cy_bg - 5, "W")]
        ):
            sy_pos = max(3, sy_off - ((tick + idx_s * 2) % 5)) & ~1
            if 0 <= sx_off < w and 0 <= sy_pos < h:
                cv[sy_pos][sx_off] = scol if (tick + idx_s) % 2 == 0 else "Y"
    else:
        if not p_ko_gone:
            walk_bob = 1 if (p_entering and ph % 4 in (1, 2)) else 0
            _stamp(cv, p_spr, px, max(2, (y_base - jump - walk_bob) & ~1), False, spr32)
        elif ph in (54, 55):
            for dx_k in range(-3, 4):
                for dy_k in range(-2, 3):
                    if (
                        0 <= px + 10 + dx_k < w
                        and 0 <= y_base + 6 + dy_k < h
                        and abs(dx_k) + abs(dy_k) <= 3
                    ):
                        cv[y_base + 6 + dy_k][px + 10 + dx_k] = "W" if (dx_k + ph) % 2 == 0 else "L"
        if not c_ko_gone:
            c_bob = 1 if (c_entering and ph % 4 in (1, 2)) else 0
            _stamp(
                cv, c_spr, cx, max(2, (_ground_y(c_spr, h - 3) - c_jump - c_bob) & ~1), False, spr32
            )
        elif ph in (54, 55):
            for dx_k in range(-3, 4):
                for dy_k in range(-2, 3):
                    if (
                        0 <= cx + 10 + dx_k < w
                        and 0 <= y_base + 6 + dy_k < h
                        and abs(dx_k) + abs(dy_k) <= 3
                    ):
                        cv[y_base + 6 + dy_k][cx + 10 + dx_k] = "W" if (dx_k + ph) % 2 == 0 else "F"
    if active and ogre_win and 26 <= ph <= 42:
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
    if active and assist_on and 24 <= ph < 52:
        ax = cx_bg + 10 + int(((ph - 24) / 39.0) * max(4, cx - cx_bg - 15))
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
    if active and (beam or ko):
        clash = int(
            px
            + 24
            + (cx - px - 25)
            * (
                0.5
                + 0.22 * math.sin(ph * 0.5)
                + (0.28 if (ko and p_win_cur) else (-0.28 if ko else 0.0))
            )
        )
        for x in range(px + 24, min(w, clash + 1)):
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
    elif active:
        span = max(4, cx - px - 25)
        p_atk = (ph // 8) % 2 == 0
        bx = (
            (px + 24 + int(((ph % 8) / 7.0) * span))
            if p_atk
            else (cx - 1 - int(((ph % 8) / 7.0) * span))
        )
        for dx in range(-2, 3):
            if 0 <= bx + dx < w:
                cv[by][bx + dx] = ("W" if ph >= 16 else "T") if p_atk else "F"
    for tx_d, ty_d, l_ph, s_start in aa_shots:
        sx0, sy0 = cx + 6, y_base + 4
        t_prog = max(0.0, min(1.0, (l_ph - (s_start - 4)) / 4.0))
        for step_f, col_t in [
            (max(0.0, t_prog - 0.18), "F"),
            (max(0.0, t_prog - 0.09), "G"),
            (t_prog, "W"),
        ]:
            bx_d = int(sx0 + (tx_d - sx0) * step_f)
            by_d = int(sy0 + (ty_d - sy0) * step_f)
            rad = 2 if col_t == "W" else 1
            for dx in range(-rad, rad + 1):
                for dy in range(-rad, rad + 1):
                    if 0 <= bx_d + dx < w and 0 <= by_d + dy < h and abs(dx) + abs(dy) <= rad:
                        cv[by_d + dy][bx_d + dx] = (
                            "W" if (dx == 0 and dy == 0 and col_t == "W") else col_t
                        )
        if l_ph >= s_start:
            ring = 4 + (l_ph - s_start)
            for dx in range(-ring, ring + 1):
                for dy in range(-ring, ring + 1):
                    d_m = abs(dx) + abs(dy)
                    if d_m in (ring - 1, ring) and 0 <= tx_d + dx < w and 0 <= ty_d + dy < h:
                        cv[ty_d + dy][tx_d + dx] = (
                            "W" if d_m == ring - 1 else ("L" if (dx + dy) % 2 == 0 else "F")
                        )
    emissive = {"T", "L", "F", "G", "W", "N_L", "N_T", "N_F"}

    def _px32(x: int, y: int) -> tuple[int, int, int] | None:
        if y < 0 or y >= h:
            return None
        if (x, y) in spr32:
            return spr32[(x, y)]
        code = cv[y][x]
        base = PAL.get(code)
        if base is not None:
            r, g, b = base
            if code != "K":
                tl = cv[y - 1][x - 1] if (y > 0 and x > 0) else "."
                br = cv[y + 1][x + 1] if (y + 1 < h and x + 1 < w) else "."
                yf = y / max(1, h - 1)
                if tl == ".":
                    r = min(255, int(r * 1.12 + 18))
                    g = min(255, int(g * 1.10 + 14))
                    b = min(255, int(b * 1.06 + 8))
                elif br == ".":
                    r = max(0, int(r * 0.84 - 8))
                    g = max(0, int(g * 0.86 - 6))
                    b = max(0, int(b * 0.92))
                else:
                    shade = 1.04 - 0.10 * yf
                    r = max(0, min(255, int(r * shade)))
                    g = max(0, min(255, int(g * shade)))
                    b = max(0, min(255, int(b * (shade + 0.03))))
            return (r, g, b)
        # 32-bit radial emissive bloom around lightning, fireballs & explosions
        gr = gg = gb = hits = 0
        for dy_g in (-1, 0, 1):
            ny = y + dy_g
            if 0 <= ny < h:
                for dx_g in (-1, 0, 1):
                    nx = x + dx_g
                    if 0 <= nx < w and cv[ny][nx] in emissive:
                        ec = PAL[cv[ny][nx]]
                        gr += ec[0]
                        gg += ec[1]
                        gb += ec[2]
                        hits += 1
        if hits:
            alpha = min(0.42, 0.14 * hits)
            return (int((gr / hits) * alpha), int((gg / hits) * alpha), int((gb / hits) * alpha))
        return None

    out = []
    for y in range(0, h, 2):
        row = []
        scan = 1.0 if (y // 2) % 2 == 0 else 0.96
        for x in range(w):
            ct = _px32(x, y)
            cb = _px32(x, y + 1)
            if ct and cb:
                rt, gt, bt = (int(c * scan) for c in ct)
                rb, gb, bb = (int(c * scan) for c in cb)
                row.append(f"\x1b[38;2;{rt};{gt};{bt};48;2;{rb};{gb};{bb}m\u2580")
            elif ct:
                rt, gt, bt = (int(c * scan) for c in ct)
                row.append(f"\x1b[38;2;{rt};{gt};{bt}m\u2580\x1b[0m")
            elif cb:
                rb, gb, bb = (int(c * scan) for c in cb)
                row.append(f"\x1b[38;2;{rb};{gb};{bb}m\u2584\x1b[0m")
            else:
                row.append("\x1b[0m ")
        out.append("  " + "".join(row) + "\x1b[0m")
    return out, lbl, (p_wins, c_wins), cameo_name, assist_on


_ANSI_PAIR = _re.compile(
    r"\x1b\[38;2;(\d+);(\d+);(\d+)(?:;48;2;(\d+);(\d+);(\d+))?m([\u2580\u2584])|\x1b\[0m( )"
)


def _scale2x_rgba(w: int, h: int, src: bytearray) -> tuple[int, int, bytearray]:
    w2, h2 = w * 2, h * 2
    dst = bytearray(w2 * h2 * 4)

    def px(x: int, y: int) -> tuple[int, int, int, int]:
        x = 0 if x < 0 else (w - 1 if x >= w else x)
        y = 0 if y < 0 else (h - 1 if y >= h else y)
        i = (y * w + x) * 4
        return (src[i], src[i + 1], src[i + 2], src[i + 3])

    for y in range(h):
        for x in range(w):
            p = px(x, y)
            a, b, c, d = px(x, y - 1), px(x + 1, y), px(x - 1, y), px(x, y + 1)
            e0 = c if (c == a and c != d and a != b) else p
            e1 = b if (a == b and a != c and b != d) else p
            e2 = c if (d == c and d != b and c != a) else p
            e3 = b if (b == d and b != a and d != c) else p
            for ox, oy, col in ((0, 0, e0), (1, 0, e1), (0, 1, e2), (1, 1, e3)):
                r, g, bl, al = col
                if al > 0:
                    shade = 1.05 if oy == 0 else 0.94
                    r = min(255, int(r * shade))
                    g = min(255, int(g * shade))
                    bl = min(255, int(bl * shade))
                di = ((y * 2 + oy) * w2 + (x * 2 + ox)) * 4
                dst[di : di + 4] = bytes((r, g, bl, al))
    return w2, h2, dst


def arena_rgba(
    tick: int,
    active: bool,
    evo_stage: int = 0,
    cols: int = 96,
    art_rows: int = 24,
    sprites_only: bool = True,
):
    rows, lbl, wins, cameo, assist = arena_rows(
        tick % 4096, active, evo_stage=evo_stage, cols=cols, art_rows=art_rows
    )
    bg_cols = {(48, 128, 252)}
    w = max(64, cols - 4)
    h = len(rows) * 2
    buf = bytearray(w * h * 4)
    for ry, line in enumerate(rows):
        s = line[2:]
        x = 0
        for m in _ANSI_PAIR.finditer(s):
            if x >= w:
                break
            if m.group(8):
                x += 1
                continue
            rt, gt, bt = int(m.group(1)), int(m.group(2)), int(m.group(3))
            ch = m.group(7)
            if m.group(4) is not None:
                rb, gb, bb = int(m.group(4)), int(m.group(5)), int(m.group(6))
                top_c, bot_c = (rt, gt, bt, 255), (rb, gb, bb, 255)
            elif ch == "\u2580":
                top_c, bot_c = (rt, gt, bt, 255), (0, 0, 0, 0)
            else:
                top_c, bot_c = (0, 0, 0, 0), (rt, gt, bt, 255)
            for idx_y, col in ((0, top_c), (1, bot_c)):
                r, g, b, a = col
                if a > 0:
                    if sprites_only and ry < len(rows) - 3 and (r, g, b) in bg_cols:
                        col = (0, 0, 0, 0)
                    elif max(r, g, b) < 95 and (r, g, b) != (0, 0, 0) and ry < len(rows) - 4:
                        # Convert dark pre-multiplied bloom halo into true 32-bit translucent glow
                        peak = max(1, max(r, g, b))
                        sc = 255.0 / peak
                        col = (
                            min(255, int(r * sc)),
                            min(255, int(g * sc)),
                            min(255, int(b * sc)),
                            min(150, int(peak * 1.4)),
                        )
                if idx_y == 0:
                    top_c = col
                else:
                    bot_c = col
            i0 = ((ry * 2) * w + x) * 4
            i1 = ((ry * 2 + 1) * w + x) * 4
            buf[i0 : i0 + 4] = bytes(top_c)
            buf[i1 : i1 + 4] = bytes(bot_c)
            x += 1
    w1, h1, buf1 = _scale2x_rgba(w, h, buf)
    w2, h2, buf2 = _scale2x_rgba(w1, h1, buf1)
    meta = {"label": lbl, "wins": list(wins), "cameo": cameo, "assist": assist, "w": w2, "h": h2}
    return w2, h2, bytes(buf2), meta
