from types import SimpleNamespace
from unittest.mock import patch

import pytest
from openai import OpenAIError

from iff import operator_query_panel as panel
from iff.ai_disclosure import DisclosedRecipient
from iff.briefing_session import BriefSession
from iff.operator_query import empty_filter, request_answer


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
