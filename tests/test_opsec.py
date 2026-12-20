import re
from pathlib import Path


def test_no_wildcard_bind_defaults():
    root = Path(__file__).resolve().parents[1]
    bad = []
    for p in root.rglob("*.py"):
        if any(x in p.parts for x in (".git", "__pycache__", "venv", "tests")):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'["\']0\.0\.0\.0["\']|--host\s+::', txt):
            bad.append(str(p.relative_to(root)))
    assert not bad, f"Wildcard 0.0.0.0 bindings found: {bad}"