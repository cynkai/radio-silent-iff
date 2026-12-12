from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from streamlit.runtime.secrets import Secrets

from iff import briefing
from iff.ai_disclosure import recipient_notice
from iff.briefing import build_context
from iff.briefing_session import BriefSession
from iff.operator_query import EXAMPLE_QUESTIONS, request_answer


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


@pytest.mark.parametrize(("filename", "contents"), [
    ("secrets.toml", b'OPENAI_API_KEY = "unterminated'),
    ("secrets.toml", b"\xff"),
    ("secrets.txt", b""),
    ("secrets.toml", None),
], ids=["broken-toml", "invalid-utf8", "invalid-path", "directory-as-toml"])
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
