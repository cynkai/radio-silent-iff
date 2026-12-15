from html import escape
from unittest.mock import patch

import pytest
from openai import OpenAIError
from streamlit.testing.v1 import AppTest

from iff.briefing import Brief, Finding
from iff.briefing_session import SESSION_LIMIT, BriefSession


pytestmark = [
    pytest.mark.usefixtures("isolated_brief_api"),
    pytest.mark.parametrize(("key", "show_example"), [("situation_briefing", True), ("sandbox_brief", False)]),
]
RETRY_LABEL = "브리핑 다시 요청 · 1회 사용"


def panel_script(key: str, show_example: bool) -> str:
    return f'''
from types import SimpleNamespace
import streamlit as st
from iff.briefing_panel import render_briefing

events = [SimpleNamespace(to_json=lambda: st.session_state.get("fixture_input", "first"), unit_id="fixture", reject_stage=None)]
render_briefing(events, [], key={key!r}, show_example={show_example!r})
'''


def test_model_markdown_and_unknown_references_stay_literal(
    monkeypatch: pytest.MonkeyPatch, key: str, show_example: bool,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    text = "**메모** <A & B>\n\n[문서](https://fixture.invalid/doc) ![사진](https://fixture.invalid/pic)"
    reference = "![참조](https://fixture.invalid/ref) <C & D>"
    finding = Finding(text=text, evidence_event_ids=[reference], rule="fixture")
    brief = Brief(summary=text, findings=[finding], recommendations=[reference])
    with patch("iff.briefing.generate_brief", return_value=brief) as generate:
        app = AppTest.from_string(panel_script(key, show_example)).run()
        app.button(key=f"{key}_generate").click().run()
        for rerun in (False, True):
            if rerun:
                app.run()
            assert not app.exception and [item.value for item in app.text] == [text, reference]
            assert any("brief-finding" in item.value and f"<s>{escape(text)}</s>" in item.value for item in app.html)
            assert any("brief-reference" in item.value and escape(reference) in item.value for item in app.html)
            assert all("fixture.invalid" not in item.value for item in app.markdown)
            assert all("fixture.invalid" not in (item.label + (item.key or "")) for item in app.button)
            assert app.session_state.brief_session.attempts == generate.call_count == 1


def test_failure_notice_follows_the_cached_brief(
    monkeypatch: pytest.MonkeyPatch, key: str, show_example: bool,
) -> None:
    script = panel_script(key, show_example)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    button = f"{key}_generate"
    raw_error = "RAW_PROVIDER_SENTINEL"
    success = Brief(summary="synthetic result", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", side_effect=[OpenAIError(raw_error), success]) as generate:
        for attempts in (1, 0):  # First session fills the cache, second session reads it.
            app = AppTest.from_string(script).run()
            assert not app.exception and not app.warning
            assert all(item.label != RETRY_LABEL for item in app.button)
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
        assert all(item.label != RETRY_LABEL for item in app.button)
        assert any("캐시된 예시" in item.value for item in app.markdown)
        generate.assert_called_once()

        monkeypatch.setenv("OPENAI_API_KEY", "test-only")
        monkeypatch.setenv("OPENAI_MODEL", "another-test-model")
        app.run().button(key=button).click().run()
        assert not app.exception and not app.warning
        assert any("LLM 생성" in item.value for item in app.markdown)
        assert any(item.value == success.summary for item in app.text)
        assert generate.call_count == 2


def test_late_retry_click_does_not_retry_a_different_failed_input(
    monkeypatch: pytest.MonkeyPatch, key: str, show_example: bool,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    with patch("iff.briefing.generate_brief", side_effect=OpenAIError("fixture")) as generate:
        app = AppTest.from_string(panel_script(key, show_example)).run()
        app.button(key=f"{key}_generate").click().run()
        app.session_state.fixture_input = "second"
        app.run().button(key=f"{key}_generate").click().run()
        retry, = [item for item in app.button if item.label == RETRY_LABEL]

        # The underlying input changes between rendering the button and handling its click.
        app.session_state.fixture_input = "first"
        retry.click().run()
        assert not app.exception and len(app.warning) == 1
        assert app.session_state.brief_session.attempts == generate.call_count == 2


def test_explicit_retry_only_replaces_the_current_session_failure(
    monkeypatch: pytest.MonkeyPatch, key: str, show_example: bool,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    script = panel_script(key, show_example)
    button = f"{key}_generate"
    success = Brief(summary="recovered result", findings=[], recommendations=[])
    responses = [OpenAIError("first failure"), OpenAIError("private retry error"), success]
    with patch("iff.briefing.generate_brief", side_effect=responses) as generate:
        app = AppTest.from_string(script).run()
        app.button(key=button).click().run()
        previous_retry_key = None
        for attempts in (1, 2):
            assert not app.exception and len(app.warning) == 1
            assert "private retry error" not in app.warning[0].value
            assert "private retry error" not in repr(app.session_state)
            assert app.session_state.brief_session.attempts == generate.call_count == attempts
            app.button(key=button).click().run()
            assert generate.call_count == attempts
            retry, = [item for item in app.button if item.label == RETRY_LABEL]
            assert retry.key.startswith(f"{key}_retry_") and not retry.disabled
            assert retry.key != previous_retry_key
            previous_retry_key = retry.key
            retry.click().run()

        assert not app.exception and not app.warning
        assert all(item.label != RETRY_LABEL for item in app.button)
        assert any(item.value == success.summary for item in app.text)
        app.button(key=button).click().run()
        assert any(item.value == success.summary for item in app.text)
        assert app.session_state.brief_session.attempts == generate.call_count == 3

        reader = AppTest.from_string(script)
        reader.session_state.brief_session = BriefSession(attempts=SESSION_LIMIT)
        reader.run().button(key=button).click().run()
        assert not reader.exception and len(reader.warning) == 1
        assert any("캐시된 예시" in item.value for item in reader.markdown)
        retry, = [item for item in reader.button if item.label == RETRY_LABEL]
        assert retry.disabled and reader.session_state.brief_session.attempts == SESSION_LIMIT
        assert generate.call_count == 3
