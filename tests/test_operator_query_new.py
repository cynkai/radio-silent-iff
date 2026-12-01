from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from openai import OpenAIError
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from iff import detect, scenarios
from iff.briefing import BriefUnavailable, event_id
from iff.briefing_session import BriefLimitReached, BriefSession
from iff.events import to_dicts
from iff.operator_query import (AnswerSentence, EXAMPLE_QUESTIONS, build_answer,
                                empty_filter, interpret_question, request_answer, select_events, verify_answer)


@pytest.fixture
def logs():
    events = [event for result in scenarios.run_all(seed=42, include_grace=True, include_rogue=True).values()
              for event in result["events"]]
    return events, detect.run_rules(to_dicts(events))


@pytest.mark.parametrize("changes", [
    {"bearing_min": -1., "bearing_max": 210.}, {"bearing_min": 200.},
    {"time_min_ns": 20, "time_max_ns": 10}, {"rule": "R999"},
    {"decision": "ACCEPT"}, {"unit_id": "drop table"}, {"sql": "select *"},
    {"time_min_ns": "100"},
])
def test_filter_schema_rejects_invalid_fields(changes):
    with pytest.raises(ValidationError):
        empty_filter(**changes)


def test_mocked_filter_conversion():
    response = MagicMock()
    response.choices[0].finish_reason = "stop"
    response.choices[0].message.refusal = None
    response.choices[0].message.content = empty_filter(bearing_min=190., bearing_max=210.).model_dump_json()
    with patch("iff.operator_query._setting", return_value="test"), patch("iff.operator_query.OpenAI") as sdk:
        create = sdk.return_value.__enter__.return_value.chat.completions.create
        create.return_value = response
        result = interpret_question(" \t\u2003summarize  these\nrecords\u3000\n")
    assert result.bearing_min == 190
    assert create.call_args.kwargs["response_format"]["json_schema"]["strict"]
    assert create.call_args.kwargs["messages"][-1]["content"] == "summarize  these\nrecords"


@pytest.mark.parametrize("question", ["", " \t\n", "\u00a0\u2003\u3000"])
@pytest.mark.parametrize("api_key", ["", "test-only"])
def test_blank_question_rejected_before_session_or_sdk(question: str, api_key: str) -> None:
    session = BriefSession(attempts=5, query_results={"existing": "cached"})
    with (patch("iff.operator_query._setting", return_value=api_key),
          patch.object(BriefSession, "request_query") as request,
          patch("iff.operator_query.OpenAI") as sdk):
        with pytest.raises(BriefUnavailable):
            request_answer(session, question, [], [])
    request.assert_not_called()
    sdk.assert_not_called()
    assert session.attempts == 5 and session.query_results == {"existing": "cached"}


@pytest.mark.parametrize("question", ["", " \t\n", "\u00a0\u2003\u3000"])
def test_blank_interpret_question_rejected_before_sdk(question: str) -> None:
    with patch("iff.operator_query._setting", return_value="test-only"), patch("iff.operator_query.OpenAI") as sdk:
        with pytest.raises(BriefUnavailable):
            interpret_question(question)
    sdk.assert_not_called()


def test_outer_whitespace_reuses_canonical_question_cache() -> None:
    session = BriefSession()
    canonical = "summarize  these\nrecords"
    with (patch("iff.operator_query._setting", return_value="test-only"),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        first = request_answer(session, f" \t\u2003{canonical}\u3000\n", [], [])
        assert request_answer(session, canonical, [], []) == first
    interpret.assert_called_once_with(canonical)
    assert session.attempts == 1 and len(session.query_results) == 1


def test_citation_must_exist_and_stay_inside_filter(logs):
    events, alerts = logs
    filters = empty_filter(bearing_min=190., bearing_max=210.)
    answer = build_answer(filters, events, alerts, offline=True)
    assert answer.sentences and all(verify_answer(answer, events, alerts))
    outside = next(event for event in events if event not in select_events(filters, events, alerts))
    bad = [AnswerSentence(text=answer.sentences[0].text, evidence_event_ids=["E-missing"]),
           AnswerSentence(text=answer.sentences[0].text, evidence_event_ids=[event_id(outside)]),
           AnswerSentence(text="근거 없는 수락 주장", evidence_event_ids=answer.sentences[0].evidence_event_ids)]
    assert verify_answer(answer.model_copy(update={"sentences": bad}), events, alerts) == [False] * 3


def test_all_filter_dimensions_and_wrapping(logs):
    events, alerts = logs
    event = events[0]
    filters = empty_filter(time_min_ns=event.ts_ns, time_max_ns=event.ts_ns,
                          unit_id=event.unit_id, decision=event.decision)
    selected = select_events(filters, events, alerts)
    assert event in selected
    assert all(item.ts_ns == event.ts_ns and item.unit_id == event.unit_id and item.decision == event.decision for item in selected)
    assert len(selected) < len(events)
    wrapped = select_events(empty_filter(bearing_min=270., bearing_max=30.), events, alerts)
    assert all(event.bearing_deg >= 270 or event.bearing_deg <= 30 for event in wrapped)
    assert select_events(empty_filter(rule="R3"), events, alerts)


@pytest.mark.usefixtures("isolated_brief_api")
def test_shared_quota_and_cache(logs, monkeypatch: pytest.MonkeyPatch):
    events, alerts = logs
    session = BriefSession(attempts=4)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    with patch("iff.briefing.generate_brief") as generate, patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret:
        first = request_answer(session, "first", events, alerts)
        assert request_answer(session, "first", events, alerts) == first
        assert session.attempts == 5 and interpret.call_count == 1
        with pytest.raises(BriefLimitReached):
            session.request("uncached briefing")
        with pytest.raises(BriefLimitReached):
            request_answer(session, "second", events, alerts)
        generate.assert_not_called()
        assert interpret.call_count == 1 and session.attempts == 5


def test_offline_examples_derive_current_logs_without_network(logs):
    events, alerts = logs
    session = BriefSession()
    with patch("iff.operator_query._setting", return_value=""), patch("iff.operator_query.OpenAI") as sdk:
        for question in EXAMPLE_QUESTIONS:
            answer = request_answer(session, question, events, alerts)
            assert answer.offline and answer.sentences and all(verify_answer(answer, events, alerts))
        sdk.assert_not_called()
    assert session.attempts == 0 and len(session.query_results) == 3


def test_query_app_calls_only_on_click():
    with patch("iff.operator_query._setting", return_value="test"), patch("iff.operator_query.interpret_question", return_value=empty_filter(rule="R3")) as interpret:
        app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=30).run()
        interpret.assert_not_called()
        app.button(key="operator_query_submit").click().run()
        assert interpret.call_count == 1 and not app.exception
        app.button(key="operator_query_submit").click().run()
        assert interpret.call_count == 1
        assert app.session_state.brief_session.attempts == 1
        app.text_input(key="operator_question").set_value("\u00a0\u2003\t\n").run()
        assert app.button(key="operator_query_submit").disabled
        assert not app.button(key="operator_example_submit").disabled
        app.button(key="operator_example_submit").click().run()
        assert not app.exception and app.session_state.operator_answer.offline
        assert interpret.call_count == 1 and app.session_state.brief_session.attempts == 1


@pytest.fixture
def query_panel() -> AppTest:
    return AppTest.from_string('''
import streamlit as st
from iff.events import Event
from iff.operator_query_panel import render_operator_query

st.checkbox("Unrelated control", key="unrelated")
render_operator_query([Event(
    ts_ns=1, interrogator_id="fixture", bearing_deg=200., range_m=1.,
    component="C1", unit_id="00000001", epoch=1, nonce_hex="00",
    rtt_ns=None, decision="REJECT", reject_stage="FORMAT", scenario="fixture",
)], [])
''').run()


def assert_query_failure(app: AppTest, category: str) -> None:
    assert not app.exception
    assert len(app.info) == 1 and category in app.info[0].value
    assert all("RAW_PROVIDER_SENTINEL" not in item.value
               for group in (app.info, app.caption, app.markdown, app.code) for item in group)
    assert not any("기본 예시" in item.value for item in app.caption)
    assert not any("brief-finding" in item.value for item in app.markdown)
    assert len(app.code) == 0


def test_answer_labels_the_submitted_question_as_plain_text(query_panel: AppTest) -> None:
    question = "초안 **v2**와 `v1`의 차이?"
    draft = "다음 질문"
    label = f"조회한 질문 · {question}"
    with (patch("iff.operator_query._setting", return_value="test-only"),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        query_panel.text_input(key="operator_question").set_value(question).run()
        query_panel.button(key="operator_query_submit").click().run()
        assert label in [item.value for item in query_panel.text]

        query_panel.text_input(key="operator_question").set_value(draft).run()
        assert label in [item.value for item in query_panel.text]
        interpret.assert_called_once_with(question)

        query_panel.button(key="operator_query_submit").click().run()
        labels = [item.value for item in query_panel.text]
        assert f"조회한 질문 · {draft}" in labels and label not in labels


@pytest.mark.usefixtures("isolated_brief_api")
def test_offline_query_failure_persists_until_example_recovery(query_panel: AppTest) -> None:
    app = query_panel
    app.button(key="operator_example_submit").click().run()
    assert any("brief-finding" in item.value for item in app.markdown)
    app.text_input(key="operator_question").set_value("새로운 임의 질문").run()
    with patch("iff.operator_query.OpenAI") as sdk:
        app.button(key="operator_query_submit").click().run()
        assert_query_failure(app, "오프라인")
        app.checkbox(key="unrelated").check().run()
        assert_query_failure(app, "오프라인")
        app.button(key="operator_example_submit").click().run()
    assert not app.exception and len(app.info) == 0
    assert any("brief-finding" in item.value for item in app.markdown)
    assert len(app.code) == 1 and app.session_state.brief_session.attempts == 0
    sdk.assert_not_called()


@pytest.mark.usefixtures("isolated_brief_api")
def test_query_quota_notice_does_not_call_provider(query_panel: AppTest) -> None:
    app = query_panel
    app.session_state.brief_session.attempts = 5
    with patch("iff.operator_query._setting", return_value="test-only"), patch("iff.operator_query.OpenAI") as sdk:
        app.button(key="operator_query_submit").click().run()
    assert_query_failure(app, "외부 요청 5회")
    assert app.session_state.brief_session.attempts == 5
    sdk.assert_not_called()


@pytest.mark.usefixtures("isolated_brief_api")
@pytest.mark.parametrize(("error", "category"), [
    (OpenAIError("RAW_PROVIDER_SENTINEL"), "OpenAI 요청에 실패"),
    (BriefUnavailable("RAW_PROVIDER_SENTINEL"), "응답을 조회 조건으로"),
    (ValidationError.from_exception_data("RAW_PROVIDER_SENTINEL", []), "응답을 조회 조건으로"),
], ids=["provider", "incomplete", "invalid"])
def test_query_provider_failure_notice(
    query_panel: AppTest, error: OpenAIError | BriefUnavailable | ValidationError, category: str,
) -> None:
    with (patch("iff.operator_query._setting", return_value="test-only"),
          patch("iff.operator_query.interpret_question", side_effect=error) as interpret):
        query_panel.button(key="operator_query_submit").click().run()
    assert_query_failure(query_panel, category)
    assert query_panel.session_state.brief_session.attempts == 1
    interpret.assert_called_once()
