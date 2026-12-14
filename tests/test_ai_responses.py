from unittest.mock import patch

import httpx
import pytest
from openai import OpenAIError

from iff.briefing import Brief, BriefUnavailable
from iff.briefing_session import BriefSession
from iff.operator_query import empty_filter, request_answer


pytestmark = pytest.mark.usefixtures("isolated_brief_api")
malformed_response = pytest.mark.parametrize(("content_type", "body"), [
    pytest.param("text/html", b"<html>private gateway reply</html>", id="html"),
    pytest.param("text/plain; charset=base64", b"private gateway reply", id="non-text-charset"),
    pytest.param("text/plain; charset=rot13", b"private gateway reply", id="transform-charset"),
    pytest.param("application/json", b'{"private":', id="truncated-json"),
    pytest.param("application/json", b'{"private":' + b'7' * 4500 + b'}', id="oversized-integer"),
    pytest.param("application/json", b'{"private":"\xff"}', id="invalid-utf8"),
    pytest.param("application/json", b'{"choices":{"private":1}}', id="choices-object"),
    pytest.param("application/json", b'{"choices":[null]}', id="null-choice"),
    pytest.param("application/json", b'{"choices":[{"finish_reason":"stop"}]}', id="missing-message"),
    pytest.param("application/json", b'{"choices":[{"finish_reason":"stop","message":"private"}]}', id="text-message"),
])


@pytest.fixture(autouse=True)
def configure_test_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ai.invalid/v1")


@malformed_response
def test_malformed_brief_reuses_the_fallback_across_sessions(content_type: str, body: bytes) -> None:
    response = httpx.Response(200, content=body, headers={"Content-Type": content_type})
    session, reader = BriefSession(), BriefSession()
    with patch.object(httpx.HTTPTransport, "handle_request", return_value=response) as send:
        result = session.request("{}")
        assert result.cached_example and result.generation_failed
        assert "private" not in repr(result)
        assert session.request("{}") == reader.request("{}") == result
        assert session.attempts == send.call_count == 1
        assert reader.attempts == 0


def completion(content: str, *, finish_reason: str = "stop", refusal: str | None = None) -> httpx.Response:
    message = {"role": "assistant", "content": content, "refusal": refusal}
    return httpx.Response(200, json={
        "id": "fixture", "object": "chat.completion", "created": 1, "model": "fixture",
        "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}],
    })


def test_misleading_charset_does_not_change_valid_json() -> None:
    brief = Brief(summary="테스트 응답", findings=[], recommendations=[])
    response = completion(brief.model_dump_json())
    response.headers["Content-Type"] = "application/json; charset=base64"
    with patch.object(httpx.HTTPTransport, "handle_request", return_value=response):
        assert BriefSession().request("{}").brief == brief


@malformed_response
def test_malformed_question_response_allows_explicit_retry(content_type: str, body: bytes) -> None:
    response = httpx.Response(200, content=body, headers={"Content-Type": content_type})
    session = BriefSession()
    valid = completion(empty_filter().model_dump_json())
    with patch.object(httpx.HTTPTransport, "handle_request", side_effect=[response, valid]) as send:
        with pytest.raises((BriefUnavailable, OpenAIError)) as error:
            request_answer(session, "fixture", [], [])
        assert "private" not in str(error.value)
        assert session.attempts == send.call_count == 1 and not session.query_results
        answer = request_answer(session, "fixture", [], [])
        assert not answer.offline and answer.filters == empty_filter()
        assert request_answer(session, "fixture", [], []) == answer
        assert session.attempts == send.call_count == 2


@pytest.mark.parametrize(("finish_reason", "refusal", "accepted"), [
    ("stop", None, True), ("length", None, False), ("stop", "private refusal", False),
], ids=["complete", "truncated", "refused"])
def test_only_complete_non_refused_briefs_are_accepted(
    finish_reason: str, refusal: str | None, accepted: bool,
) -> None:
    brief = Brief(summary="fixture", findings=[], recommendations=[])
    response = completion(brief.model_dump_json(), finish_reason=finish_reason, refusal=refusal)
    with patch.object(httpx.HTTPTransport, "handle_request", return_value=response):
        result = BriefSession().request("{}")
    assert (result.brief == brief) is accepted
    assert result.cached_example is not accepted
    assert result.generation_failed is not accepted
