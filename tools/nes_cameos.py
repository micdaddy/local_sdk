NES_PAL = {
    "R": (252, 48, 56),
    "U": (48, 128, 252),
    "C": (255, 206, 155),
    "H": (198, 124, 62),
    "G": (54, 212, 78),
    "Y": (255, 224, 0),
    "T": (0, 229, 255),
    "M": (255, 118, 184),
    "W": (255, 255, 255),
    "K": (24, 28, 44),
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
            ".....KKKKKK.....",
            "....KOOOOOOK....",
            "...KOOOHHHHOK...",
            "..KOOOHHHHHHOK..",
            ".KOOOHHHHHHHHOK.",
            ".KHHWKHHHHKWKHHK",
            ".KHHKKHHHHKKHHHK",
            "KHHHHHHHHHHHHDDK",
            ".KDDDDDDDDDDDDK.",
            "...KKCCCCCCKK...",
            "..KCCCCCCCCCCK..",
            "..KCCCDDDDCCC K.".replace(" ", ""),
            "..KKKK....KKKK..",
            ".KDDDDK..KDDDDK.",
        ],
    ),
    (
        "LINK",
        "T",
        [
            "......KKKK......",
            ".....KGGGGK.....",
            "....KGGGGGGK....",
            "...KGGYYYYGGK...",
            "..KGGCCCCCCCCK..",
            "..KCCKWKCCKWCK..",
            "..KCCKKKCCKKCK..",
            "...KCCCCCCCCK...",
            "..KKGGGGGGGGKK..",
            ".KGGGGYYYYGGGGK.",
            "KCCGGGGGGGGGGCCK",
            ".KKGGGGGGGGGGKK.",
            "...KHHHHHHHHK...",
            "...KDDK..KDDK...",
        ],
    ),
    (
        "LUIGI",
        "G",
        [
            "....KKKKKKKK....",
            "...KGGGGGGGGK...",
            "..KGGGGGGGGGGGK.",
            "..KHHHCCCCCCK...",
            ".KHCHCCKWKCCK...",
            ".KHCHCCKKKCCCK..",
            "..KHHCCCCCCCCK..",
            "...KKGGUUUUGGKK.",
            "..KGGGGUUUUGGGGK",
            ".KCCGGGUYYUGGGCCK".replace("KCCGGGUYYUGGGCCK", "KCCGGGUYYUGGGCCK")[:16],
            ".KKGGGGUUUUGGGGKK"[:16],
            "...KUUUUUUUUUK..",
            "...KHHHK.KHHHK..",
            "..KDDDDK.KDDDDK.",
        ],
    ),
    (
        "PEACH",
        "M",
        [
            ".....KY.KY.YK...",
            "....KYYYYYYYYK..",
            "...KYYYYYYYYYYK.",
            "..KYYCCCCCCCCYYK",
            "..KYCCKWKCCKWCCK",
            "..KYCCKKKCCKKCCK",
            "...KYCCCCCCCCYK.",
            "...KKMMMMMMMMKK.",
            "..KMMMMWWWWMMMMK",
            ".KCCMMMMMMMMMMCCK"[:16],
            ".KMMMMMMMMMMMMMK",
            "KMMMMMWWWWMMMMMK",
            ".KMMMMMMMMMMMMMK",
            "..KKKKKKKKKKKKK.",
        ],
    ),
    (
        "TOAD",
        "W",
        [
            "....KKKKKKKK....",
            "...KWWWRRRRWWK..",
            "..KWWWRRRRRRWWWK",
            ".KWWWWWRRRRWWWWWK"[:16],
            ".KWWWWWRRRRWWWWWK"[:16],
            "..KWWCCCCCCCCWWK",
            "...KCCKWKCCKWCK.",
            "...KCCKKKCCKKCK.",
            "....KCCCCCCCCK..",
            "...KKUUUUUUUUKK.",
            "..KCCUUUUUUUUCCK",
            "...KWWWWWWWWWWK.",
            "...KHHHK..KHHHK.",
            "..KDDDDK..KDDDDK",
        ],
    ),
    (
        "MARIO",
        "R",
        [
            "....KKKKKKKK....",
            "...KRRRRRRRRK...",
            "..KRRRRRRRRRRRK.",
            "..KHHHCCCCCCK...",
            ".KHCHCCKWKCCK...",
            ".KHCHCCKKKCCCK..",
            "..KHHCCCCCCCCK..",
            "...KKRRUUUURRKK.",
            "..KRRRRUUUURRRRK",
            ".KCCRRRUYYURRRCCK"[:16],
            ".KKRRRRUUUURRRRKK"[:16],
            "...KUUUUUUUUUK..",
            "...KHHHK.KHHHK..",
            "..KDDDDK.KDDDDK.",
        ],
    ),
    (
        "MEGAMAN",
        "T",
        [
            ".....KKKKKK.....",
            "....KTTTTTTK....",
            "...KTTWWWWTTK...",
            "..KTTCCCCCCCCK..",
            "..KTTCKWCCKWCK..",
            "..KTTCKKCCKKCK..",
            "...KTCCCCCCCCK..",
            "...KKUUUUUUUUKK.",
            "..KTTUUUUUUUUTTK",
            ".KTTTTUUUUUUTTTTK"[:16],
            "KTTTTTUUUUUUTTTTK"[:16],
            "...KTTTTTTTTTK..",
            "..KTTTTK.KTTTTK.",
            ".KUUUUUK.KUUUUUK",
        ],
    ),
    (
        "SAMUS",
        "O",
        [
            ".....KKKKKK.....",
            "....KRRRRRRK....",
            "...KRRYYYYRRK...",
            "..KRRGGGGGGGRRK.",
            "..KRRGGGGGGGRRK.",
            "...KRRRRRRRRK...",
            "...KKOOOOOOOKK..",
            "..KYYOOOOOOOYYK.",
            ".KRROOOOOOOOORRK",
            "KRROOOYYYYOOORRK",
            "..KRRRRRRRRRRK..",
            "...KOOOK.KOOOK..",
            "..KRRRRK.KRRRRK.",
            ".KDDDDDK.KDDDDDK",
        ],
    ),
    (
        "KIRBY",
        "M",
        [
            ".....KKKKKK.....",
            "....KMMMMMMK....",
            "...KMMWWWWMMK...",
            "..KMMMMMMMMMMK..",
            ".KMMMKWMMMMKWMMK",
            ".KMMMKKMMMMKKMMK",
            "KMMMRRMMMMMMRRMMK"[:16],
            "KMMMMMMMMMMMMMMK",
            "KMMMMMMMMMMMMMMK",
            ".KMMMMMMMMMMMMK.",
            "..KMMMMMMMMMMK..",
            "...KKRRRRRRKK...",
            "..KRRRRK.KRRRRK.",
            ".KDDDDDK.KDDDDDK",
        ],
    ),
]
PRINCESS_SHREK = [
    ".....KY.KY.YK...",
    "....KGYYYYYYGK..",
    "...KGGGGGGGGGGK.",
    "..KGGGGGGGGGGGGK",
    "..KGGKWKGGGGKWKG",
    "..KGGKKKGGGGKKKG",
    "...KGGGGGGGGGGK.",
    "...KKGGGGGGGGKK.",
    "..KGGGGYYYYGGGGK",
    ".KHHGGGGGGGGGGHHK"[:16],
    ".KGGGGGGGGGGGGGK",
    "KGGGGGYYYYGGGGGK",
    ".KGGGGGGGGGGGGGK",
    "..KKKKKKKKKKKKK.",
]
DUCK_SHOT = [
    "....KKK......KKK....",
    "...KWWWK....KWWWK...",
    "..KWWRWWKKKKWWRWWK..",
    ".KYYWWWWWWWWWWWWYYK.",
    "KYYY.WWKWKWWKWK.YYYK",
    ".KK..RRRRRRRRRR..KK.",
    "....KHHRRRRRRHHK....",
    "...KOOOK....KOOOK...",
    "..KYYYYK....KYYYYK..",
]
DUCK_FALL = [
    "...KOOOK....KOOOK...",
    "..KHHRRRRRRRRRRHHK..",
    ".KWWHHHHHHHHHHHHWWK.",
    "..KGGGGGGGGGGGGGGK..",
    "...KGGKWKGGGGKWKK...",
    "....KGGGGOOOOGGK....",
    ".....KOOOOOOOO K....".replace(" ", ""),
    "......KYYYYYYK......",
    ".......KKKKKK.......",
]
DUCK_FRAMES = [
    [
        ".....KKKKK..........",
        "....KHHHHHK.........",
        "...KHHDDDHHK..KKKK..",
        "..KHDDDDDDHHKKGGGGK.",
        ".KHDDDDDDHHHHGGKWKGO",
        "KHHHHHHHHRRRRWWWWWOO",
        ".KKKKKKRRRRRRRRKKKK.",
        ".....KOOOK..KYYYYK..",
        "......KKK....KKKK...",
    ],
    [
        "....................",
        "..............KKKK..",
        "..KKKKKKKK...KGGGGK.",
        ".KHHHHHHHHKKKGGKWKGO",
        "KHDDDDDDDDHHHWWWWWOO",
        ".KKKKKKKKRRRRRRKKKK.",
        ".....KOOOK..KYYYYK..",
        "......KKK....KKKK...",
        "....................",
    ],
    [
        "....................",
        "..............KKKK..",
        ".............KGGGGK.",
        "...KKKKKKKKKKGGKWKGO",
        "..KHDDDDDDDHHWWWWWOO",
        "...KKKKKKKKRRRRKKKK.",
        ".....KOOOK..KYYYYK..",
        "......KKK....KKKK...",
        "....................",
    ],
    [
        "....................",
        "..............KKKK..",
        ".............KGGGGK.",
        "....KKKKKKKKKGGKWKGO",
        ".....KRRRRRRRWWWWWOO",
        "...KHDDDDDDHRRRKKKK.",
        "..KHDDDDDHH.KOOOK...",
        "...KKKKKKK..KYYYYK..",
        ".............KKKK...",
    ],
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
