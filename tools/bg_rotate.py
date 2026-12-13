import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def rotate_bg(repo_root: Path, pick_name: str | None = None, opacity: float = 0.34) -> Path | None:
    lib = repo_root / "assets" / "backgrounds"
    lib.mkdir(parents=True, exist_ok=True)
    imgs = sorted([p for p in lib.iterdir() if p.suffix.lower() in EXTS])
    if not imgs:
        return None
    state_file = repo_root / "assets" / ".bg_state.json"
    idx = 0
    if state_file.exists():
        try:
            idx = (json.loads(state_file.read_text(encoding="utf-8")).get("index", -1) + 1) % len(
                imgs
            )
        except Exception:
            idx = 0
    chosen = (
        next((p for p in imgs if p.name.lower() == pick_name.lower()), imgs[idx])
        if pick_name
        else imgs[idx]
    )
    idx = imgs.index(chosen)
    state_file.write_text(
        json.dumps({"index": idx, "current": chosen.name}, indent=2), encoding="utf-8"
    )

    tag = hashlib.sha1(f"{chosen.name}:{chosen.stat().st_mtime_ns}:{idx}".encode()).hexdigest()[:8]
    for old in (repo_root / "assets").glob(".bg_active_*"):
        old.unlink(missing_ok=True)

    try:
        import numpy as np
        from PIL import Image

        src = Image.open(chosen).convert("RGB")
        _, h = src.size
        arr = np.asarray(src, dtype=np.float32)
        yy = np.linspace(0.0, 1.0, h)[:, None, None]
        hud_fade = np.clip(0.35 + 0.65 * (yy / 0.24), 0.35, 1.0)
        arr = np.clip(arr * hud_fade, 0, 255).astype(np.uint8)
        out_path = (repo_root / "assets" / f".bg_active_{tag}.png").resolve()
        Image.fromarray(arr).save(out_path, optimize=True)
    except ImportError:
        out_path = (repo_root / "assets" / f".bg_active_{tag}{chosen.suffix.lower()}").resolve()
        shutil.copy2(chosen, out_path)

    wt_matches = list(
        (Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(
            "Microsoft.WindowsTerminal*/LocalState/settings.json"
        )
    )
    if wt_matches:
        wt_json = wt_matches[0]
        data = json.loads(wt_json.read_text(encoding="utf-8-sig"))
        for p in data.get("profiles", {}).get("list", []):
            if p.get("name") == "Engine-Monitor":
                p["backgroundImage"] = str(out_path)
                p["backgroundImageOpacity"] = opacity
                p["backgroundImageStretchMode"] = "fill"
        wt_json.write_text(json.dumps(data, indent=4), encoding="utf-8")
    print(f"[BG {idx + 1}/{len(imgs)}] Active Engine-Monitor background: {chosen.name}")
    return out_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    pick = sys.argv[1] if len(sys.argv) > 1 else None
    rotate_bg(root, pick)
