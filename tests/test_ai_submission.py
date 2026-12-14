from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from iff.briefing import Brief
from iff.operator_query import empty_filter


FIRST_URL = "https://first.invalid/private-path"
NEXT_URL = "https://second.invalid/private-path"


def assert_confirmation_requested(app: AppTest, host: str) -> None:
    assert not app.exception
    assert app.session_state.brief_session.attempts == 0
    assert any(host in item.value for item in app.caption)
    assert any("다시" in item.value for item in app.info)
    assert all("private-" not in item.value for group in (app.info, app.caption, app.text) for item in group)
    assert "private-" not in repr(app.session_state)


@pytest.mark.parametrize(("initial_key", "initial_url", "new_url", "host"), [
    ("private-key", FIRST_URL, NEXT_URL, "second.invalid"),
    ("private-key", FIRST_URL, "https://first.invalid/private-other", "first.invalid"),
    ("private-key", FIRST_URL + "?q=private-one", FIRST_URL + "?q=private-one/", "first.invalid"),
    ("", FIRST_URL, FIRST_URL, "first.invalid"),
], ids=["host", "path", "query-trailing-slash", "offline-to-live"])
def test_question_requires_another_click_after_a_silent_change(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch, initial_key: str, initial_url: str, new_url: str, host: str,
) -> None:
    app = query_panel
    monkeypatch.setenv("OPENAI_API_KEY", initial_key)
    monkeypatch.setenv("OPENAI_BASE_URL", initial_url)
    app.text_input(key="operator_question").set_value("unsent draft").run()
    original = "first.invalid" if initial_key else "외부 AI 요청이 꺼져 있습니다"
    assert any(original in item.value for item in app.caption)

    # Do not rerun until the click: the user is still looking at the previous notice.
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", new_url)
    with patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret:
        app.button(key="operator_query_submit").click().run()
        interpret.assert_not_called()
        assert_confirmation_requested(app, host)
        assert app.text_input(key="operator_question").value == "unsent draft"

        app.button(key="operator_query_submit").click().run()
        assert not app.exception and not app.session_state.operator_query_result.answer.offline
        assert app.session_state.operator_query_result.question == "unsent draft"
        assert str(interpret.call_args.kwargs["service"].base_url) == new_url
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and interpret.call_count == app.session_state.brief_session.attempts == 1


def test_example_stays_local_when_ai_is_enabled_between_renders(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", NEXT_URL)
    with patch("iff.operator_query.interpret_question") as interpret:
        query_panel.button(key="operator_example_submit").click().run()
        assert not query_panel.exception and query_panel.session_state.operator_query_result.answer.offline
        assert query_panel.session_state.brief_session.attempts == 0
        interpret.assert_not_called()


@pytest.mark.parametrize(("name", "value"), [
    ("OPENAI_BASE_URL", "https://first.invalid/private-other"),
    ("OPENAI_MODEL", "private-other-model"),
])
def test_draft_rerender_discloses_changes_hidden_by_the_same_host(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch, name: str, value: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", FIRST_URL)
    app = query_panel.run()
    monkeypatch.setenv(name, value)
    with patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret:
        app.text_input(key="operator_question").set_value("new draft").run()
        assert any("변경" in item.value and "first.invalid" in item.value for item in app.caption)
        assert all("private-" not in item.value for item in app.caption)
        assert app.session_state.brief_session.attempts == 0
        interpret.assert_not_called()

        app.button(key="operator_query_submit").click().run()
        assert not app.exception and app.session_state.operator_query_result.question == "new draft"
        assert app.session_state.brief_session.attempts == interpret.call_count == 1


@pytest.mark.usefixtures("isolated_brief_api")
@pytest.mark.parametrize("button", ["situation_briefing_generate", "sandbox_brief_generate"])
def test_each_briefing_panel_checks_its_own_previous_notice(
    monkeypatch: pytest.MonkeyPatch, button: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", FIRST_URL)
    app = AppTest.from_string('''
from types import SimpleNamespace
from iff.briefing_panel import render_briefing

events = [SimpleNamespace(to_json=lambda: "{}", unit_id="fixture", reject_stage=None)]
render_briefing(events, [])
render_briefing(events, [], key="sandbox_brief", show_example=False)
''').run()
    assert not app.exception and sum("first.invalid" in item.value for item in app.caption) == 2

    monkeypatch.setenv("OPENAI_BASE_URL", NEXT_URL)
    result = Brief(summary="synthetic result", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", return_value=result) as generate:
        app.button(key=button).click().run()
        generate.assert_not_called()
        assert_confirmation_requested(app, "second.invalid")

        app.button(key=button).click().run()
        assert not app.exception and any(item.value == result.summary for item in app.text)
        assert str(generate.call_args.kwargs["service"].base_url) == NEXT_URL
        app.button(key=button).click().run()
        assert not app.exception and generate.call_count == app.session_state.brief_session.attempts == 1
