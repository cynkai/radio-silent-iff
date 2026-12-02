import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from iff.operator_query import empty_filter


@pytest.mark.parametrize("option", ["browser.gatherUsageStats", "server.showEmailPrompt"])
def test_first_launch_opts_out_of_streamlit_data_collection(option: str, tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("STREAMLIT_")}
    # Switch profiles after Python has found its installed packages, before Streamlit loads settings.
    probe = (
        "import json, os, sys\n"
        "os.environ['HOME'] = os.environ['USERPROFILE'] = sys.argv[1]\n"
        "from streamlit import get_option\n"
        "print(json.dumps(get_option(sys.argv[2])))"
    )
    output = subprocess.check_output(
        [sys.executable, "-c", probe, str(tmp_path), option],
        cwd=Path(__file__).resolve().parents[1], env=env, text=True, timeout=15,
    )
    assert json.loads(output) is False


def test_uncaught_exception_hides_details_from_visitors() -> None:
    marker = "private diagnostic fixture"
    app = AppTest.from_string(f"raise RuntimeError({marker!r})").run()

    (error,) = app.exception
    assert error.message
    assert marker not in error.message
    assert not error.proto.type
    assert not error.stack_trace


@pytest.mark.usefixtures("isolated_brief_api")
def test_ai_transfer_notices_precede_request_buttons() -> None:
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run(timeout=30)
    assert not app.exception
    elements = list(app.main)
    for key, terms in (
        ("situation_briefing_generate", ("OpenAI", "이벤트 ID", "기체 ID", "거절 단계", "경보 규칙", "심각도", "근거 이벤트 ID")),
        ("operator_query_submit", ("OpenAI", "입력한 질문", "예시 답변 보기")),
    ):
        before_button = elements[:elements.index(app.button(key=key))]
        captions = [node.value for node in before_button if node.type == "caption"]
        assert any(all(term in caption for term in terms) for caption in captions), key


def test_question_input_requests_no_browser_autocomplete(query_panel: AppTest) -> None:
    assert query_panel.text_input(key="operator_question").proto.autocomplete == "off"


@pytest.mark.usefixtures("isolated_brief_api")
def test_clear_question_history_preserves_briefing_and_quota(query_panel: AppTest) -> None:
    app = query_panel
    question = "private submitted fixture"
    briefing = app.session_state.brief_session.request("separate briefing fixture")
    app.checkbox(key="unrelated").check().run()
    with (patch("iff.operator_query._setting", return_value="test-only"),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        app.text_input(key="operator_question").set_value("private draft fixture").run()
        assert app.session_state.operator_answer_question == question
        assert app.session_state.brief_session.query_results

        app.button(key="operator_query_clear").click().run()
        app.run()
        assert not app.exception and app.checkbox(key="unrelated").value
        assert app.text_input(key="operator_question").value == ""
        assert "operator_answer" not in app.session_state
        assert "operator_answer_question" not in app.session_state
        assert all(question not in item.value for item in app.text)
        assert not app.code
        session = app.session_state.brief_session
        assert not session.query_results and session.attempts == 1
        assert session.lookup("separate briefing fixture") == briefing
        interpret.assert_called_once_with(question)

        app.button(key="operator_example_submit").click().run()
        assert not app.exception and app.session_state.operator_answer.offline
        assert app.session_state.brief_session.attempts == 1
        interpret.assert_called_once_with(question)

        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and app.session_state.operator_answer_question == question
        assert app.session_state.brief_session.attempts == interpret.call_count == 2


@pytest.mark.usefixtures("isolated_brief_api")
def test_clear_question_history_after_error_with_no_events(query_panel: AppTest) -> None:
    app = query_panel
    app.text_input(key="operator_question").set_value("private offline draft").run()
    app.button(key="operator_query_submit").click().run()
    assert any("오프라인" in item.value for item in app.info)
    app.session_state["hide_events"] = True
    app.run()
    app.button(key="operator_query_clear").click().run()
    assert any("질문 기록을 지웠습니다" in item.value for item in app.info)
    app.session_state["hide_events"] = False
    app.run()

    assert not app.exception
    assert app.text_input(key="operator_question").value == ""
    assert not any("이 질문을 조회할 수 없습니다" in item.value for item in app.info)
    assert not app.session_state.brief_session.query_results
    assert app.session_state.brief_session.attempts == 0
