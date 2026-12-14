from types import SimpleNamespace
from unittest.mock import patch

import pytest
from openai import OpenAIError
from streamlit.testing.v1 import AppTest

from iff import operator_query_panel as panel
from iff.ai_disclosure import DisclosedRecipient
from iff.briefing_session import BriefSession
from iff.operator_query import EXAMPLE_QUESTIONS, empty_filter, request_answer


@pytest.mark.parametrize("example", [False, True], ids=["submitted", "example"])
def test_previous_answer_only_appears_with_its_records(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch, example: bool,
) -> None:
    app = query_panel
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    question = EXAMPLE_QUESTIONS[0] if example else "submitted fixture"
    submit = "operator_example_submit" if example else "operator_query_submit"
    app.session_state["event_notes"] = ["a", "b"]
    # Cover both an empty result and an example with visible answer text.
    with patch("iff.operator_query.interpret_question", return_value=empty_filter(time_min_ns=101)) as interpret:
        app.text_input(key="operator_question").set_value(question).run()
        app.button(key=submit).click().run()
        app.text_input(key="operator_question").set_value("unsent draft").run()
        assert not app.exception and question in app.text[0].value
        filters = app.code[0].value
        assert any("brief-finding" in item.value for item in app.markdown) == example

        for notes, alerts in [(["a", "c"], []), (["a", "b"], [{"rule": "fixture", "evidence": []}])]:
            app.session_state["event_notes"] = notes
            app.session_state["fixture_alerts"] = alerts
            app.run()
            assert not app.exception and not app.text and not app.code
            assert not any("brief-finding" in item.value or "console-badge" in item.value for item in app.markdown)
            assert any("기록이 바뀌어" in item.value for item in app.info)
            assert app.text_input(key="operator_question").value == "unsent draft"

            app.session_state["event_notes"] = ["b", "a"]
            app.session_state["fixture_alerts"] = []
            app.run()
            assert not app.exception and question in app.text[0].value and app.code[0].value == filters
            assert app.session_state.brief_session.attempts == interpret.call_count == (0 if example else 1)

        app.session_state["event_notes"] = ["a", "b", "b"]
        app.run()
        assert not app.text and not app.code
        app.button(key=submit).click().run()
        assert not app.exception and app.code
        assert (question if example else "unsent draft") in app.text[0].value
        assert app.session_state.brief_session.attempts == interpret.call_count == (0 if example else 2)


@pytest.mark.parametrize(("initial_key", "setting", "value"), [
    ("", "OPENAI_API_KEY", "test-only"),
    ("test-only", "OPENAI_API_KEY", ""),
    ("test-only", "OPENAI_MODEL", "another-model"),
    ("test-only", "OPENAI_BASE_URL", "https://fixture.invalid/v1?tenant=private-route"),
], ids=["enabled", "disabled", "changed-model", "changed-route"])
def test_failed_question_notice_tracks_service_settings(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch, initial_key: str, setting: str, value: str,
) -> None:
    app = query_panel
    monkeypatch.setenv("OPENAI_API_KEY", initial_key)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://fixture.invalid/v1")
    error = "OpenAI 요청에 실패" if initial_key else "오프라인에서"
    with patch("iff.operator_query.interpret_question", side_effect=OpenAIError("provider fixture")) as interpret:
        app.text_input(key="operator_question").set_value("submitted fixture").run()
        app.button(key="operator_query_submit").click().run()
        app.checkbox(key="unrelated").check().run()
        assert not app.exception and error in app.info[0].value
        app.text_input(key="operator_question").set_value("unsent draft").run()

        with monkeypatch.context() as changed:
            changed.setenv(setting, value)
            app.run()
            assert not app.exception and not app.code and not app.text
            assert any("AI 설정이 변경" in item.value for item in app.info)
            assert all(error not in item.value for item in app.info)
            assert "private-route" not in repr(app.session_state)

        app.run()
        assert not app.exception and not app.code and error in app.info[0].value
        assert app.text_input(key="operator_question").value == "unsent draft"
        assert app.session_state.brief_session.attempts == interpret.call_count == (1 if initial_key else 0)


def test_record_change_hides_previous_failure_but_keeps_session_limit(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = query_panel
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    with patch("iff.operator_query.interpret_question", side_effect=OpenAIError("fixture")) as interpret:
        app.run()
        app.button(key="operator_query_submit").click().run()
        assert "OpenAI 요청에 실패" in app.info[0].value
        app.session_state["event_notes"] = ["different"]
        app.run()
        assert not app.exception and "기록이 바뀌어" in app.info[0].value
        assert not app.code and not app.text
        app.session_state["event_notes"] = [""]
        app.run()
        assert "OpenAI 요청에 실패" in app.info[0].value
        assert app.session_state.brief_session.attempts == interpret.call_count == 1

        app.session_state.brief_session.attempts = panel.SESSION_LIMIT
        app.button(key="operator_query_submit").click().run()
        app.session_state["event_notes"] = ["different"]
        monkeypatch.setenv("OPENAI_MODEL", "another-model")
        app.run()
        assert not app.exception and "모두 사용" in app.info[0].value
        assert app.session_state.brief_session.attempts == panel.SESSION_LIMIT
        interpret.assert_called_once()


@pytest.mark.parametrize("draft", ["", "new draft"], ids=["unrelated", "edit"])
def test_history_clear_confirmation_only_appears_on_click(query_panel: AppTest, draft: str) -> None:
    app = query_panel
    app.button(key="operator_query_clear").click().run()
    assert not app.exception and "질문 기록을 지웠습니다" in app.info[0].value
    if draft:
        app.text_input(key="operator_question").set_value(draft).run()
    else:
        app.checkbox(key="unrelated").check().run()
    assert not app.exception and not app.code and not app.text
    assert app.text_input(key="operator_question").value == draft
    assert all("질문 기록을 지웠습니다" not in item.value for item in app.info)
    assert not app.session_state.brief_session.query_results
    assert app.session_state.brief_session.attempts == 0


def test_session_with_an_older_notice_does_not_display_it_or_refill_history(query_panel: AppTest) -> None:
    app = query_panel
    app.button(key="operator_query_clear").click().run()
    app.session_state["operator_query_result"] = SimpleNamespace(notice="legacy notice", answer=None)
    app.run()
    assert not app.exception and not app.info and not app.code
    assert not app.session_state.brief_session.query_results


def test_clear_before_dispatch_does_not_send_or_refill_history(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    session = BriefSession()
    state = SimpleNamespace(brief_session=session)
    monkeypatch.setattr(panel, "st", SimpleNamespace(session_state=state))
    disclosed = DisclosedRecipient(panel.query_service().cache_key)

    def delayed_dispatch(*args, **kwargs):
        panel._clear_question_history()
        return request_answer(*args, **kwargs)

    with (patch.object(panel, "request_answer", side_effect=delayed_dispatch),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as generate):
        panel._submit_question(session, "old", [], [], example=False, disclosed=disclosed,
                               generation=session.query_generation)
    generate.assert_not_called()
    assert not session.query_results and session.attempts == 0
    assert "질문 기록을 지웠습니다" in state.operator_query_result.notice


@pytest.mark.parametrize("clear", [True, False], ids=["clear", "new-question"])
@pytest.mark.parametrize("fail", [False, True], ids=["late-success", "late-error"])
def test_late_reply_cannot_replace_newer_question_state(
    monkeypatch: pytest.MonkeyPatch, clear: bool, fail: bool,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    session = BriefSession()
    state = SimpleNamespace(brief_session=session)
    monkeypatch.setattr(panel, "st", SimpleNamespace(session_state=state))
    disclosed = DisclosedRecipient(panel.query_service().cache_key)

    def submit(question: str) -> None:
        panel._submit_question(session, question, [], [], example=False, disclosed=disclosed,
                               generation=session.query_generation)

    def interpret(question: str, *, service):
        if question == "old":
            # Finish the newer UI action before the original request returns.
            if clear:
                panel._clear_question_history()
            else:
                submit("new")
            if fail:
                raise OpenAIError("late provider error")
        return empty_filter()

    with patch("iff.operator_query.interpret_question", side_effect=interpret) as generate:
        submit("old")
    result = state.operator_query_result
    assert session.attempts == generate.call_count == (1 if clear else 2)
    if clear:
        assert not result.question and result.answer is None
        assert "질문 기록을 지웠습니다" in result.notice
        assert not session.query_results
    else:
        assert result.question == "new" and result.answer is not None
        assert not result.notice
