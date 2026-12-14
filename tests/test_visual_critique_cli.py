from pathlib import Path
from unittest.mock import patch

from tools.visual_critique import DEFAULT_CRITIQUE_PROMPT, CritiqueReport, main


def test_main_resolves_relative_out_prefix() -> None:
    dummy = CritiqueReport(url="http://127.0.0.1:8090", model="gemma4")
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
    )
