from unittest.mock import patch

import pytest
from openai import OpenAIError
from streamlit.testing.v1 import AppTest

from iff.briefing import Brief


@pytest.mark.usefixtures("isolated_brief_api")
@pytest.mark.parametrize(("key", "show_example"), [("situation_briefing", True), ("sandbox_brief", False)])
def test_failure_notice_follows_the_cached_brief(
    monkeypatch: pytest.MonkeyPatch, key: str, show_example: bool,
) -> None:
    script = f'''
from types import SimpleNamespace
from iff.briefing_panel import render_briefing

events = [SimpleNamespace(to_json=lambda: "{{}}", unit_id="fixture", reject_stage=None)]
render_briefing(events, [], key={key!r}, show_example={show_example!r})
'''
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    button = f"{key}_generate"
    raw_error = "RAW_PROVIDER_SENTINEL"
    success = Brief(summary="synthetic result", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", side_effect=[OpenAIError(raw_error), success]) as generate:
        for attempts in (1, 0):  # First session fills the cache, second session reads it.
            app = AppTest.from_string(script).run()
            assert not app.exception and not app.warning
            assert any("캐시된 예시" in item.value for item in app.markdown) == show_example
            for _ in range(2):
                app.button(key=button).click().run()
                assert not app.exception and len(app.warning) == 1
                assert "AI 브리핑 생성에 실패" in app.warning[0].value
                assert "추가 요청 없이" in app.warning[0].value
                assert any("캐시된 예시" in item.value for item in app.markdown)
                assert any("오프라인 예시" in item.value for item in app.caption)
                messages = (app.warning, app.error, app.info, app.caption, app.text, app.markdown)
                assert all(raw_error not in item.value for group in messages for item in group)
                assert raw_error not in repr(app.session_state)
                assert app.session_state.brief_session.attempts == attempts
                generate.assert_called_once()

        monkeypatch.delenv("OPENAI_API_KEY")
        app.run().button(key=button).click().run()
        assert not app.exception and not app.warning
        assert any("캐시된 예시" in item.value for item in app.markdown)
        generate.assert_called_once()

        monkeypatch.setenv("OPENAI_API_KEY", "test-only")
        monkeypatch.setenv("OPENAI_MODEL", "another-test-model")
        app.run().button(key=button).click().run()
        assert not app.exception and not app.warning
        assert any("LLM 생성" in item.value for item in app.markdown)
        assert any(item.value == success.summary for item in app.text)
        assert generate.call_count == 2
