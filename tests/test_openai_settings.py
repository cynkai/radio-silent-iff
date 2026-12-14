from pathlib import Path
from traceback import format_exception
from unittest.mock import ANY, MagicMock, patch

import httpx
import pytest
from openai import OpenAIError
from streamlit.runtime.secrets import Secrets

from iff import briefing
from iff.ai_client import open_ai_client
from iff.ai_disclosure import recipient_notice
from iff.briefing import build_context
from iff.briefing_session import BriefSession
from iff.operator_query import EXAMPLE_QUESTIONS, OfflineQuestionUnavailable, empty_filter, request_answer


pytestmark = pytest.mark.usefixtures("isolated_brief_api")


def test_secrets_override_environment_and_default_model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "env-test-only")
    monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_API_KEY": "secrets-test-only"})
    assert briefing._setting("OPENAI_API_KEY") == "secrets-test-only"
    assert briefing._setting("OPENAI_MODEL", "gpt-4o-mini") == "gpt-4o-mini"


@pytest.mark.parametrize("disabled_key", ["", "   ", " YOUR_API_KEY ", False, True, 123])
def test_explicit_disabled_or_invalid_secret_keeps_both_features_offline(
    monkeypatch: pytest.MonkeyPatch, disabled_key: str | bool | int,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "host-test-only")
    monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_API_KEY": disabled_key})
    session = BriefSession()
    with patch("iff.briefing.open_ai_client") as brief_sdk, patch("iff.operator_query.open_ai_client") as query_sdk:
        assert session.request(build_context([], [])).cached_example
        assert request_answer(session, EXAMPLE_QUESTIONS[0], [], []).offline
        assert session.attempts == 0
        brief_sdk.assert_not_called()
        query_sdk.assert_not_called()


def assert_both_features_stay_offline() -> None:
    session = BriefSession()
    with patch("iff.briefing.open_ai_client") as brief_sdk, patch("iff.operator_query.open_ai_client") as query_sdk:
        assert session.request(build_context([], [])).cached_example
        brief_sdk.assert_not_called()
        assert request_answer(session, EXAMPLE_QUESTIONS[0], [], []).offline
        with pytest.raises(OfflineQuestionUnavailable):
            request_answer(session, "private fixture question", [], [])
        assert session.attempts == 0
        query_sdk.assert_not_called()


@pytest.mark.parametrize("source", ["environment", "secrets"])
@pytest.mark.parametrize("key", ["fixture–key", "fixture\nkey", "fixture\x7fkey"],
                         ids=["unicode", "newline", "control"])
def test_unusable_key_keeps_both_features_offline(monkeypatch: pytest.MonkeyPatch, source: str, key: str) -> None:
    if source == "secrets":
        monkeypatch.setenv("OPENAI_API_KEY", "valid-host-fixture")
        monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_API_KEY": key})
    else:
        monkeypatch.setenv("OPENAI_API_KEY", key)

    assert recipient_notice() == "현재 외부 AI 요청이 꺼져 있습니다."
    assert_both_features_stay_offline()


def test_client_rejects_unusable_key_before_opening_transport() -> None:
    with patch("iff.ai_client.DefaultHttpxClient") as transport:
        with pytest.raises(OpenAIError) as error, open_ai_client("private-fixture–key"):
            pytest.fail("client accepted an unusable API key")
        transport.assert_not_called()
    assert "private-fixture" not in str(error.value)


@pytest.mark.parametrize("base_url", [
    "", "https://relay.invalid:badport/v1", "https://relay.invalid:65536/v1",
    "https://relay.invalid:0/v1", "https://bad%41.invalid/v1", "https://xn--.invalid/v1",
    "ftp://relay.invalid/v1",
], ids=["empty", "invalid-port", "port-too-large", "zero-port", "undisclosed-host", "invalid-idna", "unsupported-scheme"])
def test_unavailable_recipient_keeps_both_features_offline(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", base_url)
    assert_both_features_stay_offline()


@pytest.mark.parametrize("userinfo", ["private-user", ":private-pass", "private%40user:private%3Apass"])
def test_url_credentials_disable_both_features_before_transport(
    monkeypatch: pytest.MonkeyPatch, userinfo: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "selected-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shell.invalid/v1")
    url = f"https://{userinfo}@relay.invalid:8443/v1"
    monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_BASE_URL": url})

    assert recipient_notice() == "설정된 전송 주소를 사용할 수 없어 외부 AI 요청이 꺼져 있습니다."
    assert_both_features_stay_offline()
    with patch("iff.ai_client.DefaultHttpxClient") as transport:
        with pytest.raises(OpenAIError) as error, open_ai_client("selected-key"):
            pytest.fail("client accepted credentials in the URL")
        transport.assert_not_called()
    assert userinfo not in "".join(format_exception(error.value))


def test_client_rejects_undisclosed_recipient_before_opening_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://bad%41.invalid/private-fixture")
    with patch("iff.ai_client.DefaultHttpxClient", side_effect=AssertionError("opened HTTP client")) as transport:
        with pytest.raises(OpenAIError) as error, open_ai_client("test-only"):
            pytest.fail("client accepted an undisclosed recipient")
        transport.assert_not_called()
    assert "private-fixture" not in str(error.value)


@pytest.mark.parametrize(("name", "value"), [
    ("SSL_CERT_FILE", "private-fixture.pem"),
    ("https_proxy", "unsupported://private-fixture.invalid"),
    ("https_proxy", "https://proxy.invalid:private-fixture"),
], ids=["missing-certificate", "proxy-scheme", "proxy-port"])
def test_transport_setup_errors_hide_local_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, value: str,
) -> None:
    monkeypatch.setenv("no_proxy", "localhost")
    monkeypatch.setenv(name, str(tmp_path / value) if name == "SSL_CERT_FILE" else value)
    with pytest.raises(OpenAIError) as error, open_ai_client("test-only"):
        pytest.fail("client ignored invalid transport settings")
    assert "private-fixture" not in "".join(format_exception(error.value))


def test_client_does_not_relabel_caller_errors_as_setup_failures() -> None:
    with pytest.raises(ValueError, match="caller error"), open_ai_client("test-only"):
        raise ValueError("caller error")


def test_sdk_uses_endpoint_validated_before_transport_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://original.invalid/v1")

    def open_transport() -> httpx.Client:
        monkeypatch.setenv("OPENAI_BASE_URL", "https://changed.invalid/v1")
        return httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP request")))

    monkeypatch.setattr("iff.ai_client.DefaultHttpxClient", open_transport)
    with open_ai_client("test-only") as client:
        assert str(client.base_url) == "https://original.invalid/v1/"


@pytest.mark.parametrize("ambient", ["shell-fixture", "모의"], ids=["ascii", "non-ascii"])
def test_both_requests_ignore_ambient_sdk_headers(monkeypatch: pytest.MonkeyPatch, ambient: str) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ai.invalid/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
    monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_API_KEY": "selected-key"})
    monkeypatch.setenv("OPENAI_ORG_ID", ambient)
    monkeypatch.setenv("OPENAI_PROJECT_ID", ambient)
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", f"Authorization: Bearer override\nX-Fixture: {ambient}")

    session = BriefSession()
    brief = briefing.Brief(summary="fixture", findings=[], recommendations=[])
    responses = [
        httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", "content": result.model_dump_json()},
        }]})
        for result in (brief, empty_filter())
    ]
    with patch.object(httpx.HTTPTransport, "handle_request", side_effect=responses) as send:
        assert session.request("{}").brief == brief
        assert not request_answer(session, "fixture", [], []).offline
    assert send.call_count == 2
    for call in send.call_args_list:
        headers = call.args[0].headers
        assert headers["Authorization"] == "Bearer selected-key"
        assert "X-Fixture" not in headers
        assert "OpenAI-Organization" not in headers
        assert "OpenAI-Project" not in headers


@pytest.mark.parametrize(("name", "invalid"), [
    ("OPENAI_BASE_URL", ""), ("OPENAI_BASE_URL", "https://user:fixture@relay.invalid/v1"),
    ("OPENAI_API_KEY", "fixture–key"),
])
def test_correcting_setting_in_same_session_restores_live_results(
    monkeypatch: pytest.MonkeyPatch, name: str, invalid: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", " \tcustom.A/+~=\n")
    context = build_context([], [])
    question = EXAMPLE_QUESTIONS[0]
    session = BriefSession()
    live_brief = briefing.Brief(summary="fixture", findings=[], recommendations=[])
    with (patch("iff.briefing.generate_brief", return_value=live_brief) as generate,
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        with monkeypatch.context() as invalid_setting:
            invalid_setting.setenv(name, invalid)
            assert session.request(context).cached_example
            assert request_answer(session, question, [], []).offline
            assert session.attempts == 0

        assert briefing._setting("OPENAI_API_KEY") == "custom.A/+~="
        assert session.request(context).brief == live_brief
        assert not request_answer(session, question, [], []).offline
        assert session.attempts == 2
        generate.assert_called_once()
        interpret.assert_called_once_with(question, service=ANY)


@pytest.mark.parametrize(("env_key", "expected_key"), [
    (" host-test-only ", "host-test-only"), ("YOUR_API_KEY", ""),
])
def test_missing_secret_uses_environment_and_blank_model_uses_default(
    monkeypatch: pytest.MonkeyPatch, env_key: str, expected_key: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", env_key)
    monkeypatch.setenv("OPENAI_MODEL", "host-model")
    monkeypatch.setattr(briefing.st, "secrets", {"OPENAI_MODEL": "  "})
    assert briefing._setting("OPENAI_API_KEY") == expected_key
    assert briefing._setting("OPENAI_MODEL", "gpt-4o-mini") == "gpt-4o-mini"


def configure_real_secrets(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", " host-test-only ")
    monkeypatch.setenv("OPENAI_MODEL", "host-model")
    monkeypatch.setattr(briefing.st, "secrets", Secrets())
    config = MagicMock()
    config.get_option.return_value = [str(path)]
    monkeypatch.setattr("streamlit.runtime.secrets.config", config)


def test_recipient_uses_project_secrets_before_shell_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "secrets.toml"
    path.write_text('OPENAI_BASE_URL = "https://project.invalid/private-path"\n', encoding="utf-8")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shell.invalid")
    configure_real_secrets(path, monkeypatch)

    assert recipient_notice() == "설정된 전송 주소는 `https://project.invalid`입니다."


def test_non_string_recipient_in_project_secrets_stays_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "secrets.toml"
    path.write_text('OPENAI_BASE_URL = ["https://project.invalid"]\n', encoding="utf-8")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shell.invalid")
    configure_real_secrets(path, monkeypatch)

    notice = recipient_notice()
    assert "외부 AI 요청이 꺼져 있습니다." in notice
    assert "shell.invalid" not in notice
    assert_both_features_stay_offline()


@pytest.mark.parametrize(("filename", "contents"), [
    ("secrets.toml", b'OPENAI_API_KEY = "unterminated'),
    ("secrets.toml", b"\xff"),
    ("secrets.toml", br'OPENAI_API_KEY = "private\u0000fixture"'),
    ("secrets.txt", b""),
    ("secrets.toml", None),
], ids=["broken-toml", "invalid-utf8", "unexportable-key", "invalid-path", "directory-as-toml"])
def test_invalid_real_secrets_keep_both_features_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str, contents: bytes | None,
) -> None:
    path = tmp_path / filename
    if contents is None:
        path.mkdir()
    else:
        path.write_bytes(contents)
    configure_real_secrets(path, monkeypatch)
    session = BriefSession()
    with patch("iff.briefing.open_ai_client") as brief_sdk, patch("iff.operator_query.open_ai_client") as query_sdk:
        result = session.request(build_context([], []))
        answer = request_answer(session, EXAMPLE_QUESTIONS[0], [], [])
    assert result.cached_example and answer.offline
    assert session.attempts == 0
    assert briefing._setting("OPENAI_API_KEY") == ""
    assert briefing._setting("OPENAI_MODEL", "gpt-4o-mini") == "gpt-4o-mini"
    brief_sdk.assert_not_called()
    query_sdk.assert_not_called()


def test_missing_real_secrets_use_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configure_real_secrets(tmp_path / "missing.toml", monkeypatch)
    assert briefing._setting("OPENAI_API_KEY") == "host-test-only"
    assert briefing._setting("OPENAI_MODEL", "gpt-4o-mini") == "host-model"
