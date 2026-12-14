import json
import os
import subprocess
import sys
from pathlib import Path
from shutil import copyfile
from unittest.mock import ANY, patch

import pytest
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.util import patch_config_options

from iff.ai_disclosure import recipient_notice
from iff.operator_query import EXAMPLE_QUESTIONS, empty_filter


def test_default_pytest_session_isolates_contributor_credentials(tmp_path: Path) -> None:
    home = tmp_path / "home"
    for directory, key in ((home, "HOME_TEST_SECRET"), (tmp_path, "PROJECT_TEST_SECRET")):
        settings = directory / ".streamlit" / "secrets.toml"
        settings.parent.mkdir(parents=True)
        settings.write_text(f'{key} = "private-fixture"\n', encoding="utf-8")

    copyfile(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text('''
import os
from urllib.request import getproxies_environment

import streamlit as st

def test_credentials_are_isolated() -> None:
    for key in ("HOME_TEST_SECRET", "PROJECT_TEST_SECRET"):
        assert st.secrets.get(key) is None
        assert os.environ[key] == "original-fixture"
    assert os.getenv("OPENAI_API_KEY") is None
    assert os.getenv("OPENAI_MODEL") is None
    assert os.getenv("OPENAI_BASE_URL") is None
    for key in ("SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "https_proxy", "ALL_PROXY", "no_proxy"):
        assert os.getenv(key) is None
    assert {"http", "https", "all", "no"}.isdisjoint(getproxies_environment())
    assert os.environ["OTHER_PROXY"] == "unrelated-fixture"
''', encoding="utf-8")
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env.update(
        HOME=str(home), USERPROFILE=str(home), PYTHONPATH=os.pathsep.join(sys.path),
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", OPENAI_API_KEY="host-fixture", OPENAI_MODEL="host-model",
        OPENAI_BASE_URL="https://host-fixture.invalid/v1",
        SSL_CERT_FILE="missing.pem", SSL_CERT_DIR="missing",
        HTTP_PROXY="http://proxy.invalid", https_proxy="http://proxy.invalid",
        ALL_PROXY="http://proxy.invalid", no_proxy="host-fixture.invalid",
        Http_Proxy="http://proxy.invalid", Https_Proxy="unsupported://fixture.invalid",
        ALL_proxy="http://proxy.invalid", NO_proxy="localhost", OTHER_PROXY="unrelated-fixture",
        HOME_TEST_SECRET="original-fixture", PROJECT_TEST_SECRET="original-fixture",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "test_probe.py"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def project_streamlit_option(option: str, profile: Path) -> bool | str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("STREAMLIT_")}
    # Switch profiles after Python has found its installed packages, before Streamlit loads settings.
    probe = (
        "import json, os, sys\n"
        "os.environ['HOME'] = os.environ['USERPROFILE'] = sys.argv[1]\n"
        "from streamlit import get_option\n"
        "print(json.dumps(get_option(sys.argv[2])))"
    )
    output = subprocess.check_output(
        [sys.executable, "-c", probe, str(profile), option],
        cwd=Path(__file__).resolve().parents[1], env=env, text=True, timeout=15,
    )
    return json.loads(output)


@pytest.mark.parametrize("option", ["browser.gatherUsageStats", "server.showEmailPrompt"])
def test_first_launch_opts_out_of_streamlit_data_collection(option: str, tmp_path: Path) -> None:
    assert project_streamlit_option(option, tmp_path) is False


def test_uncaught_exception_hides_details_from_visitors(tmp_path: Path) -> None:
    marker = "private diagnostic fixture"
    option = "client.showErrorDetails"
    with patch_config_options({option: project_streamlit_option(option, tmp_path)}):
        app = AppTest.from_string(f"raise RuntimeError({marker!r})").run()

    (error,) = app.exception
    assert error.message
    assert marker not in error.message
    assert not error.proto.type
    assert not error.stack_trace


@pytest.mark.usefixtures("isolated_brief_api")
@pytest.mark.parametrize(("api_key", "base_url", "expected"), [
    ("test-only", None, "`https://api.openai.com`"),
    ("test-only", "https://relay.invalid:8443/private-fixture-path@v1"
     "?key=private-fixture-query@v2#private-fixture-fragment", "`https://relay.invalid:8443`"),
    ("test-only", "https://private-fixture-user:private-fixture-pass@relay.invalid:8443/v1",
     "설정된 전송 주소를 사용할 수 없어 외부 AI 요청이 꺼져 있습니다."),
    ("", "https://private-fixture-offline.invalid", "현재 외부 AI 요청이 꺼져 있습니다."),
    ("test-only", "", "설정된 전송 주소를 사용할 수 없어 외부 AI 요청이 꺼져 있습니다."),
], ids=["default", "custom", "url-credentials", "offline", "empty-override"])
def test_ai_transfer_notices_precede_request_buttons(
    monkeypatch: pytest.MonkeyPatch, api_key: str, base_url: str | None, expected: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", api_key)
    if base_url is not None:
        monkeypatch.setenv("OPENAI_BASE_URL", base_url)
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run(timeout=30)
    assert not app.exception
    for panel, key, terms in (
        ("situation_briefing", "situation_briefing_generate",
         ("이벤트 ID", "기체 ID", "거절 단계", "경보 규칙", "심각도", "근거 이벤트 ID")),
        ("operator_query", "operator_query_submit", ("입력한 질문", "예시 답변 보기")),
    ):
        elements = list(app.container(key=panel))
        before_button = elements[:elements.index(app.button(key=key))]
        captions = [node.value for node in before_button if node.type == "caption"]
        assert any(all(term in caption for term in terms) for caption in captions), key
        assert any(expected in caption for caption in captions), key
    assert all("private-fixture-" not in caption.value for caption in app.caption)


@pytest.mark.parametrize(("url", "expected"), [
    ("http://[::1]:8000/v1", "`http://[::1]:8000`"),
    ("https://bücher.example/v1", "`https://xn--bcher-kva.example`"),
    ("https://bad`host.invalid/v1", "외부 AI 요청이 꺼져 있습니다."),
    ("https://relay.invalid:badport/v1", "외부 AI 요청이 꺼져 있습니다."),
])
def test_recipient_notice_formats_displayable_origins(
    monkeypatch: pytest.MonkeyPatch, url: str, expected: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    assert expected in recipient_notice()


def test_question_input_requests_no_browser_autocomplete(query_panel: AppTest) -> None:
    assert query_panel.text_input(key="operator_question").proto.autocomplete == "off"


@pytest.mark.parametrize("draft", ["  private unsent draft  ", ""])
def test_question_draft_survives_hidden_controls_until_clear(query_panel: AppTest, draft: str) -> None:
    app = query_panel
    question = "private submitted fixture"

    def toggle_events(*, clear: bool = False) -> None:
        app.session_state["hide_events"] = True
        app.run()
        assert not app.exception and not app.text_input and not app.selectbox
        if clear:
            app.button(key="operator_query_clear").click().run()
            assert question not in repr(app.session_state)
            assert "private unsent draft" not in repr(app.session_state)
            assert not app.session_state.brief_session.query_results
        app.session_state["hide_events"] = False
        app.run()
        assert not app.exception and app.session_state.brief_session.attempts == 1

    with (patch.dict(os.environ, OPENAI_API_KEY="test-only"),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        app.text_input(key="operator_question").set_value(draft).run()
        app.selectbox(key="operator_example").select(EXAMPLE_QUESTIONS[1]).run()

        toggle_events()
        assert app.text_input(key="operator_question").value == draft
        assert app.selectbox(key="operator_example").value == EXAMPLE_QUESTIONS[1]
        assert app.session_state.operator_query_result.question == question

        for clear in (True, False):
            toggle_events(clear=clear)
            assert app.text_input(key="operator_question").value == ""
            assert app.selectbox(key="operator_example").value == EXAMPLE_QUESTIONS[0]
            assert app.session_state.operator_query_result.answer is None
            assert question not in repr(app.session_state)
            assert "private unsent draft" not in repr(app.session_state)
        interpret.assert_called_once_with(question, service=ANY)


@pytest.mark.usefixtures("isolated_brief_api")
def test_clear_question_history_preserves_briefing_and_quota(query_panel: AppTest) -> None:
    app = query_panel
    question = "private submitted fixture"
    briefing = app.session_state.brief_session.request("separate briefing fixture")
    app.checkbox(key="unrelated").check().run()
    with (patch.dict(os.environ, OPENAI_API_KEY="test-only"),
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        app.text_input(key="operator_question").set_value("private draft fixture").run()
        assert app.session_state.operator_query_result.question == question
        assert app.session_state.brief_session.query_results

        app.button(key="operator_query_clear").click().run()
        app.run()
        assert not app.exception and app.checkbox(key="unrelated").value
        assert app.text_input(key="operator_question").value == ""
        assert app.session_state.operator_query_result.answer is None
        assert app.session_state.operator_query_result.question is None
        assert question not in repr(app.session_state)
        assert all(question not in item.value for item in app.text)
        assert not app.code
        session = app.session_state.brief_session
        assert not session.query_results and session.attempts == 1
        interpret.assert_called_once_with(question, service=ANY)

        app.button(key="operator_example_submit").click().run()
        assert not app.exception and app.session_state.operator_query_result.answer.offline
        assert app.session_state.brief_session.attempts == 1
        interpret.assert_called_once_with(question, service=ANY)

        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and app.session_state.operator_query_result.question == question
        assert app.session_state.brief_session.attempts == interpret.call_count == 2
    assert session.lookup("separate briefing fixture") == briefing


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


def test_question_display_tracks_the_configured_endpoint(
    query_panel: AppTest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = query_panel
    question, draft = "submitted fixture", "unsent draft"
    first_url = "https://first.invalid/v1"
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", first_url)
    replies = [empty_filter(time_min_ns=101), empty_filter(time_min_ns=202)]
    with patch("iff.operator_query.interpret_question", side_effect=replies) as interpret:
        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and json.loads(app.code[0].value)["time_min_ns"] == 101
        app.text_input(key="operator_question").set_value(draft).run()
        assert any(question in item.value for item in app.text)

        monkeypatch.setenv("OPENAI_BASE_URL", "https://second.invalid/v1")
        app.run()
        assert not app.exception and app.text_input(key="operator_question").value == draft
        assert all(question not in item.value for item in app.text)
        assert all(json.loads(item.value)["time_min_ns"] != 101 for item in app.code)
        assert app.session_state.brief_session.attempts == interpret.call_count == 1

        app.text_input(key="operator_question").set_value(question).run()
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and json.loads(app.code[0].value)["time_min_ns"] == 202
        assert app.session_state.brief_session.attempts == interpret.call_count == 2

        monkeypatch.setenv("OPENAI_BASE_URL", first_url)
        app.run()
        app.button(key="operator_query_submit").click().run()
        assert not app.exception and json.loads(app.code[0].value)["time_min_ns"] == 101
        assert app.session_state.brief_session.attempts == interpret.call_count == 2

        monkeypatch.delenv("OPENAI_API_KEY")
        app.run()
        assert not app.exception and all(question not in item.value for item in app.text)
        assert all(json.loads(item.value)["time_min_ns"] != 101 for item in app.code)
        app.button(key="operator_example_submit").click().run()
        assert not app.exception and app.session_state.operator_query_result.answer.offline
        assert app.session_state.brief_session.attempts == interpret.call_count == 2
