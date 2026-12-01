from collections.abc import Iterator

import pytest

from iff import briefing


@pytest.fixture
def isolated_brief_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setattr(briefing.st, "secrets", {})
    briefing._cached_brief.clear()
    yield
    briefing._cached_brief.clear()
