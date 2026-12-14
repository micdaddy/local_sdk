import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.visual_critique import DEFAULT_CRITIQUE_PROMPT, main  # noqa: E402


def test_main_resolves_relative_out_prefix() -> None:
    dummy = SimpleNamespace(desktop_critique="", mobile_critique="")
    with patch("tools.visual_critique.critique_ui", return_value=dummy) as mock_critique:
        rc = main(["http://127.0.0.1:8090", "--out-prefix", "tmp/rel_test"])

    assert rc == 0
    mock_critique.assert_called_once_with(
        "http://127.0.0.1:8090",
        prompt=DEFAULT_CRITIQUE_PROMPT,
        model="gemma4",
        viewports=("desktop", "mobile"),
        out_prefix=str(Path("tmp/rel_test").resolve()),
        use_brave=False,
        device="iphone-14",
    )
