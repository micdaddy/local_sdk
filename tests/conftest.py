import pytest


@pytest.fixture(autouse=True)
def _clean_sdk_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOCAL_SDK_BASE_URL", raising=False)
    monkeypatch.delenv("LOCAL_SDK_BASE_URLS", raising=False)