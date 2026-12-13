NES_PAL = {
    "R": (235, 36, 36),
    "U": (36, 98, 235),
    "C": (255, 206, 155),
    "H": (198, 124, 62),
    "G": (40, 178, 56),
    "Y": (255, 224, 0),
    "T": (0, 229, 255),
    "M": (255, 118, 184),
    "W": (255, 255, 255),
    "K": (16, 18, 24),
    "O": (255, 112, 0),
    "D": (168, 112, 62),
    # 4-step hue-shifted 16-bit RGB ramps (shadow, mid, base, highlight)
    "_SHADOW": (0, 0, 0),
    "_MID": (128, 128, 128),
    "_BASE": (255, 255, 255),
    "_HIGHLIGHT": (255, 255, 255),
    # Colored selective outlines (sel-out)
    "_SEL_OUT_RED": (255, 0, 0),
    "_SEL_OUT_BLUE": (0, 0, 255),
    "_SEL_OUT_GREEN": (0, 255, 0),
}
CAMEOS = [
    (
        "GOOMBA",
        "H",
        [
            "...HHHH...",
            "..HHHHHH..",
            ".HHHHHHHH.",
            "HHKHHHHKHH",
            "HHHHHHHHHH",
            "..CCCCCC..",
            ".CCCCCCCC.",
            ".KK....KK.",
        ],
    ),
    (
        "LINK",
        "T",
        [
            "....GG....",
            "...GGGG...",
            "..GGGGGG..",
            ".CCCKKCCC.",
            ".CCCCCCCC.",
            "..GGGGGG..",
            ".GGGGGGGG.",
            "CCGGGGGGCC",
            "..HHHHHH..",
            "..CC..CC..",
        ],
    ),
    (
        "LUIGI",
        "G",
        [
            "..GGGGG...",
            ".GGGGGGGGG",
            ".HHHCCCH..",
            "HCHCCCCHCC",
            "HCHCCCCCHH",
            "..CCCCCC..",
            "..GGUUGG..",
            ".GGGUUUGGG",
            "CCGUYYUGCC",
            "..UUUUUU..",
            "..HH..HH..",
        ],
    ),
    (
        "PEACH",
        "M",
        [
            "...Y.Y.Y..",
            "...YYYYY..",
            "..YYYYYYY.",
            ".YCCKCCKY.",
            ".YCCCCCCY.",
            "..MMMMMM..",
            ".MMMMMMMM.",
            "CCMMMMMMCC",
            "MMMMMMMMMM",
            ".MMMMMMMM.",
        ],
    ),
    (
        "TOAD",
        "W",
        [
            "..WWWRWW..",
            ".WWRRRRRW.",
            "WWRRRRRRWW",
            "WWWRRRWWWW",
            "..CCKCCK..",
            "..CCCCCC..",
            "..UUUUUU..",
            ".CCUUUUCC.",
            "..WWWWWW..",
            "..HH..HH..",
        ],
    ),
    (
        "MARIO",
        "R",
        [
            "..RRRRR...",
            ".RRRRRRRRR",
            ".HHHCCCH..",
            "HCHCCCCHCC",
            "HCHCCCCCHH",
            "..CCCCCC..",
            "..RRUURR..",
            ".RRRUUURRR",
            "CCRUYYURCC",
            "..UUUUUU..",
            "..HH..HH..",
        ],
    ),
    (
        "MEGAMAN",
        "T",
        [
            "...TTTT...",
            "..TTTTTT..",
            ".TTCCCCCT.",
            ".TTCKCCKT.",
            "..TCCCCCT.",
            "..UUUUUU..",
            ".TTUUUUUUT",
            "TTUUUUUUUT",
            "..TTTTTT..",
            ".TTT..TTT.",
        ],
    ),
    (
        "SAMUS",
        "O",
        [
            "...RRRR...",
            "..RRRRRR..",
            ".RRGGGGGR.",
            ".RRRRRRRR.",
            "..OOOOOO..",
            ".YYOOOOOYY",
            "RROOOOOOOR",
            "..RRRRRR..",
            "..OO..OO..",
            ".RR....RR.",
        ],
    ),
    (
        "KIRBY",
        "M",
        [
            "...MMMM...",
            "..MMMMMM..",
            ".MMKMMKMM.",
            ".MMRMMMRM.",
            "MMMMMMMMMM",
            "MMMMMMMMMM",
            ".MMMMMMMM.",
            "..MMMMMM..",
            ".RR....RR.",
        ],
    ),
]
PRINCESS_SHREK = [
    "...Y.Y.Y..",
    "..GYYYYYG.",
    ".GGGGGGGGG",
    ".GGKGGKGG.",
    ".GGGGGGGG.",
    "..GGGGGG..",
    ".GGGGGGGG.",
    "GGGGGGGGGG",
    "HHGGGGGGHH",
    ".GGGGGGGG.",
]
DUCK_SHOT = ["..WW..WW..", ".WWRWWRWW.", "YWWWWWWWWY", ".HHHHHHHH.", "..OO..OO.."]
DUCK_FALL = ["..OO..OO..", ".HHHHHHHH.", "WWHHHHHHWW", ".GGGGGGGG.", "..GGKGOO.."]
DUCK_FRAMES = [
    ["..GG......", ".GGKGOO...", ".WWWW.....", "HHHHHHHH..", ".HHHHHH..."],
    ["..GG......", ".GGKGOO...", ".WWWW.....", ".HHHHHH...", "HHHHHHHH.."],
]


def _multi_tone_shading(c, base_color, step):
    """Multi-tone 16-bit shading for fighters."""
    if not c:
        return c
    c = list(c)
    # 4-step hue-shifted shading based on position/animation
    shifts = [(-45, -0.12), (-22.5, -0.06), (0, 0), (22.5, 0.06)]
    if step < len(shifts):
        angle, scale = shifts[step]
        for i in range(3):
            if c[i] > 0:
                c[i] = int(c[i] * (1 + scale))
                c[i] = max(0, min(255, c[i]))
    return tuple(c)


def scoreboard_line(lbl: str, pw: int, cw: int, cameo: str | None, assist: bool, tag: str) -> str:
    c_str = (
        f" \x1b[1;38;2;255;118;184m[{cameo} ASSIST!]\x1b[0m"
        if (cameo and assist)
        else (f" \x1b[90m[{cameo}]\x1b[0m" if cameo else "")
    )
    return (
        f"\x1b[1;38;2;255;224;0m\u26a1 PIKA {pw}\x1b[0m "
        f"\x1b[90mvs\x1b[0m "
        f"\x1b[1;38;2;255;109;0mCHAR {cw} \U0001f525\x1b[0m  "
        f"\x1b[38;2;0;229;255m({lbl})\x1b[0m"
        f"{c_str}  {tag}"
    )
