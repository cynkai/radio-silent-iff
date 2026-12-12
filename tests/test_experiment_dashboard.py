from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from iff.briefing import Brief, BriefResult, BriefUnavailable
from iff.briefing_session import BriefLimitReached, BriefSession, SESSION_LIMIT
from iff.sandbox import Attack
from visual_selectors import motion_data


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.usefixtures("isolated_brief_api")


def test_session_cache_and_budget_limit(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    session = BriefSession()
    result = BriefResult(Brief(summary="", findings=[], recommendations=[]), False)
    with patch("iff.briefing.generate_brief", return_value=result.brief) as generate:
        for _ in range(8):
            assert session.request("same") == result
        for index in range(SESSION_LIMIT - 1):
            session.request(str(index))
        with pytest.raises(BriefLimitReached):
            session.request("over budget")
    assert generate.call_count == SESSION_LIMIT
    assert session.attempts == SESSION_LIMIT
    assert session.request("same") == result


def test_failed_brief_attempts_also_exhaust_session_budget(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    session = BriefSession()
    reader = BriefSession(attempts=SESSION_LIMIT)
    with patch("iff.briefing.generate_brief", side_effect=BriefUnavailable("refused")) as generate:
        results = [session.request(str(index)) for index in range(SESSION_LIMIT)]
        same_session = session.request("0")
        other_session = reader.request("0")
        with pytest.raises(BriefLimitReached):
            session.request("retry")
    assert generate.call_count == SESSION_LIMIT
    assert all(result.cached_example for result in results)
    assert same_session == other_session == results[0]
    assert (session.attempts, reader.attempts) == (SESSION_LIMIT, SESSION_LIMIT)


def test_dashboard_calls_llm_only_after_explicit_button(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    result = BriefResult(Brief(summary="", findings=[], recommendations=[]), False)
    with patch("iff.briefing.generate_brief", return_value=result.brief) as generate:
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
        app.radio[0].set_value("공격 실험").run()
        app.button(key="FormSubmitter:sandbox_form-공격 실행").click().run()
        assert not app.exception
        generate.assert_not_called()
        assert app.session_state.sandbox_run[1].event.decision == "ACCEPT_FRIEND"
        app.button(key="sandbox_brief_generate").click().run()
        assert generate.call_count == 1
        app.button(key="sandbox_brief_generate").click().run()
        assert generate.call_count == 1
        app.session_state.brief_session = BriefSession(attempts=SESSION_LIMIT)
        app.run()
        assert not app.button(key="sandbox_brief_generate").disabled
        app.button(key="sandbox_brief_generate").click().run()
        assert not app.exception
        assert generate.call_count == 1
        assert app.session_state.brief_session.attempts == SESSION_LIMIT
        assert list(app.session_state.brief_session.results.values()) == [result]


def test_dashboard_at_cap_allows_sample_click() -> None:
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20)
    app.session_state.brief_session = BriefSession(attempts=SESSION_LIMIT)
    app.run(timeout=20)
    assert not app.button(key="situation_briefing_generate").disabled
    with patch("iff.briefing.open_ai_client") as sdk:
        app.button(key="situation_briefing_generate").click().run(timeout=20)
    assert not app.exception
    session = app.session_state.brief_session
    assert session.attempts == SESSION_LIMIT
    assert len(session.results) == 1
    assert next(iter(session.results.values())).cached_example
    sdk.assert_not_called()


def test_dashboard_at_cap_reports_cold_live_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20)
    app.session_state.brief_session = BriefSession(attempts=SESSION_LIMIT)
    app.run(timeout=20)
    assert not app.button(key="situation_briefing_generate").disabled
    with patch("iff.briefing.generate_brief") as generate:
        app.button(key="situation_briefing_generate").click().run(timeout=20)
    assert not app.exception
    assert any("외부 요청 5회를 모두 사용했습니다" in notice.value for notice in app.info)
    assert app.session_state.brief_session.attempts == SESSION_LIMIT
    generate.assert_not_called()


def test_sandbox_controls_and_traffic_render_engine_results():
    app = AppTest.from_file(str(ROOT / "app.py")).run(timeout=20)
    app.radio[0].set_value("공격 실험").run()
    app.slider(key="sandbox_relay").set_value(40)
    app.button(key="FormSubmitter:sandbox_form-공격 실행").click().run()
    assert app.session_state.sandbox_run[1].event.reject_stage == "RTT"
    app.selectbox(key="sandbox_attack").select(Attack.ROGUE)
    app.button(key="FormSubmitter:sandbox_form-공격 실행").click().run()
    assert app.session_state.sandbox_run[1].event.decision == "NO_RESPONSE"
    assert not app.tabs[0].get("plotly_chart")
    app.button(key="FormSubmitter:traffic_form-트래픽 생성").click().run(timeout=20)
    assert not app.exception
    assert len(app.tabs[1].get("plotly_chart")) + len(motion_data(app.tabs[1], "radar")) == 2
    table = app.tabs[1].dataframe[0].value
    assert table.iloc[-1]["tp"] == 75
    assert table.iloc[-1]["fp"] == 0
