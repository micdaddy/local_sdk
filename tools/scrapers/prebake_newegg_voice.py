import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import psutil

    psutil.Process(os.getpid()).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
except Exception:
    pass

from local_sdk.voice import synthesize_speech  # noqa: E402  # noqa: E402

ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def say_num(n):
    n = round(float(n or 0))
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {say_num(n % 100)}" if n % 100 else "")
    hi, lo = n // 100, n % 100
    return (
        f"{say_num(hi)} hundred"
        if lo == 0
        else f"{say_num(n // 1000)} thousand {say_num(n % 1000)}"
    )


def say_kit(x):
    kit = x.get("kit") or ""
    m = re.match(r"^(\d+)x(\d+)GB$", kit, re.I)
    if m:
        return f"{say_num(m.group(1))} by {say_num(m.group(2))} gig"
    return f"{say_num(x.get('cap', 0))} gig"


def desc(x):
    b = f"{x['brand']} " if x.get("brand") and x["brand"] != "Other" else ""
    off = f", {say_num(x['disc'])} percent off!" if x.get("disc") else "."
    ddr = str(x.get("ddr", "")).replace("DDR", "D D R ")
    spd, price = say_num(x.get("spd", 0)), say_num(x.get("price", 0))
    return f"{b}{say_kit(x)} {ddr} {spd}, {price} dollars{off}"


data_path = ROOT / "tools/dashboards/newegg_ram.json"
cache_dir = ROOT / "tools/dashboards/voice_cache"
cache_dir.mkdir(parents=True, exist_ok=True)
if not data_path.is_file():
    raise SystemExit(0)

items = json.loads(data_path.read_text(encoding="utf-8-sig"))
phrases = []
for key_fn in (
    lambda x: -x.get("disc", 0),
    lambda x: -(x.get("was", 0) - x.get("price", 0)),
    lambda x: x.get("price", 0),
):
    top = sorted(items, key=key_fn)[:1]
    if top:
        phrases.append("Top deal: " + desc(top[0]))

seen = set()
unique = [p for p in phrases if not (p in seen or seen.add(p))]
for text in unique:
    key = hashlib.sha1(f"pikachu:{text}".encode("utf-8")).hexdigest()[:16]
    if not (cache_dir / f"pikachu_{key}.wav").is_file():
        synthesize_speech(text, voice="pikachu", play=False)
