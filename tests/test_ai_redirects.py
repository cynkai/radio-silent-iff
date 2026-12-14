from collections.abc import Callable

import httpx
import pytest
from openai import NotFoundError, OpenAIError

from iff.ai_client import open_ai_client
from iff.briefing import Brief, generate_brief
from iff.operator_query import QueryFilter, interpret_question


def test_reused_client_keeps_gateway_and_per_request_parameters_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ai.invalid/v1?tenant=one")
    visited: list[bytes] = []

    def handle_request(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        visited.append(request.url.raw_path)
        return httpx.Response(200, json={"object": "list", "data": []})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    with open_ai_client("test-only") as client:
        client.models.list(extra_query={"page": "one"})
        client.models.list()
    assert visited == [b"/v1/models?tenant=one&page=one", b"/v1/models?tenant=one"]


@pytest.mark.parametrize("send", [generate_brief, interpret_question])
def test_gateway_query_follows_the_request_path_and_is_not_reapplied_to_redirects(
    monkeypatch: pytest.MonkeyPatch, send: Callable[[str], Brief | QueryFilter],
) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    query = "tenant=a%2Fb&flag&tenant=b+c&empty=&path=/"
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://ai.invalid/gw%2Fv1?{query}#local")
    visited: list[httpx.URL] = []

    def handle_request(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        visited.append(request.url)
        if len(visited) == 1:
            return httpx.Response(307, headers={"Location": "/next?route=two"})
        if len(visited) == 2:
            return httpx.Response(307, headers={"Location": "/final"})
        return httpx.Response(404, json={"error": {"message": "Synthetic end of route"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    with pytest.raises(NotFoundError):
        send("Synthetic input")
    assert [url.raw_path for url in visited] == [
        b"/gw%2Fv1/chat/completions?" + query.encode(), b"/next?route=two", b"/final",
    ]
    assert not any(url.fragment for url in visited)


@pytest.mark.parametrize("send", [generate_brief, interpret_question])
@pytest.mark.parametrize(("locations", "expected_paths"), [
    (["https://other.invalid/final"], []),
    (["http://ai.invalid/final"], []),
    (["https://ai.invalid:8443/final"], []),
    (["https://ai.invalid:0/final"], []),
    (["https://user:fixture@ai.invalid/final"], []),
    (["/moved", "//user@ai.invalid/final"], ["/moved"]),
    (["/moved", "//other.invalid/final"], ["/moved"]),
    (["/moved", "HTTPS://AI.INVALID:443/final"], ["/moved", "/final"]),
], ids=["host", "scheme", "port", "zero-port", "url-credentials", "later-url-credentials",
        "later-host-change", "same-origin"])
def test_ai_requests_follow_only_same_origin_redirects(
    monkeypatch: pytest.MonkeyPatch, send: Callable[[str], Brief | QueryFilter],
    locations: list[str], expected_paths: list[str],
) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ai.invalid/v1")
    visited: list[tuple[str, str]] = []
    redirects = iter(locations)

    def handle_request(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        visited.append((request.url.path, request.headers.get("Authorization", "")))
        location = next(redirects, None)
        if location is not None:
            return httpx.Response(307, headers={"Location": location})
        return httpx.Response(404, json={"error": {"message": "Synthetic end of route"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    with pytest.raises(OpenAIError) as error:
        send("Synthetic input")

    assert visited == [(path, "Bearer test-only") for path in ["/v1/chat/completions", *expected_paths]]
    if len(expected_paths) == len(locations):
        assert isinstance(error.value, NotFoundError)
