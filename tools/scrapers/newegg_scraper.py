import json
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

OUT_JSON = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tools/dashboards/newegg_ram.json")
BASE = "/".join(["https://newegg.com", "p", "pl"])
CATEGORIES = [
    ("100007609", "Laptop SO-DIMM"),
    ("100007611", "Desktop UDIMM"),
]
URLS = [
    (f"{BASE}?{urlencode({'N': cat_id, 'PageSize': '96', 'Order': o})}", form_label)
    for cat_id, form_label in CATEGORIES
    for o in ("3", "PRICE")
]
BRANDS = [
    "Crucial",
    "G.SKILL",
    "Corsair",
    "Kingston",
    "SK Hynix",
    "Timetec",
    "TEAMGROUP",
    "Silicon Power",
    "Samsung",
    "Patriot",
    "Mushkin",
    "ADATA",
]


def parse_specs(title):
    t = title.upper()
    ddr = next((m for m in ["DDR5", "DDR4", "DDR3"] if m in t), "Other")
    kit_m = re.search(r"\b([124])\s*X\s*(\d+)\s*GB\b", t)
    cap_m = re.search(r"(\d+)\s*GB", t)
    cap = int(cap_m.group(1)) if cap_m else 0
    kit = f"{kit_m.group(1)}x{kit_m.group(2)}GB" if kit_m else (f"1x{cap}GB" if cap else "Other")
    spd_m = re.search(r"DDR[345][-\s]?(\d{4})", t)
    spd = int(spd_m.group(1)) if spd_m else 0
    cl_m = re.search(r"\bCL\s?(\d{2})\b", t)
    cl = f"CL{cl_m.group(1)}" if cl_m else "Unknown"
    brand = next(
        (b for b in BRANDS if b.upper() in t or (b == "SK Hynix" and "HYNIX" in t)), "Other"
    )
    return ddr, cap, kit, spd, cl, brand


items, seen = [], set()
brave = next(
    (
        p
        for p in [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        ]
        if Path(p).exists()
    ),
    None,
)
with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=False,
        executable_path=brave,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--window-position=-32000,-32000",
            "--window-size=800,600",
        ],
    )
    page = browser.new_page()
    for url, form_label in URLS:
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(2500)
        cards = page.evaluate(
            r"""() => Array.from(document.querySelectorAll('a[href*="/p/"]')).map(a => {
            const box = a.closest('[class*="item-cell"],[class*="item-container"],li,article,div');
            const cur = box ? box.querySelector('[class*="price-current"]') : null;
            const was = box ? box.querySelector('[class*="price-was"]') : null;
            return {
                href: a.href, title: a.innerText.trim(), cur: cur ? cur.innerText : '',
                was: was ? was.innerText : '', text: box ? box.innerText : ''
            };
        })"""
        )
        for c in cards:
            link = c["href"].split("?")[0]
            title = re.sub(r"^QUICK\s*VIEW\s*", "", c["title"], flags=re.I).strip()
            if not link or len(title) < 20 or "/p/pl" in link or link in seen:
                continue
            pm = re.search(r"\$\s*([\d,]+\.\d{2})", c["cur"].replace("\n", ""))
            if not pm:
                continue
            seen.add(link)
            price = float(pm.group(1).replace(",", ""))
            wm = re.search(r"\$\s*([\d,]+\.\d{2})", c["was"].replace("\n", ""))
            was = float(wm.group(1).replace(",", "")) if wm else price
            disc = round((1 - price / was) * 100) if was > price else 0
            ddr, cap, kit, spd, cl, brand = parse_specs(title)
            ppgb = round(price / cap, 2) if cap else 999
            max_ppgb = 4.5 if ddr == "DDR5" else 3.0
            if disc == 0 and ppgb > max_ppgb:
                continue
            form = (
                "Laptop SO-DIMM"
                if (
                    "SO-DIMM" in title.upper()
                    or "SODIMM" in title.upper()
                    or "LAPTOP" in title.upper()
                )
                else form_label
            )
            items.append(
                {
                    "title": title,
                    "url": link,
                    "price": price,
                    "was": was,
                    "disc": disc,
                    "form": form,
                    "ddr": ddr,
                    "cap": cap,
                    "kit": kit,
                    "spd": spd,
                    "cl": cl,
                    "brand": brand,
                    "ppgb": ppgb,
                    "newegg": "Newegg" in c["text"],
                    "instock": "OUT OF STOCK" not in c["text"].upper(),
                }
            )
    browser.close()

OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
OUT_JSON.write_text(json.dumps(items, indent=2), encoding="utf-8")
print(f"Saved {len(items)} high-value SO-DIMM + Desktop UDIMM deals to {OUT_JSON}")
