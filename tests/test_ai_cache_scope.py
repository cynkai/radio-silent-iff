from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

import pytest
from openai import OpenAIError

from iff.ai_disclosure import DisclosedRecipient, RecipientChanged
from iff.ai_settings import configured_service
from iff.briefing import Brief, BriefRequest, BriefUnavailable, generate_brief
from iff.briefing_session import EXAMPLE_CACHE_LIMIT, SESSION_LIMIT, BriefLimitReached, BriefRetryUnavailable, BriefSession
from iff.operator_query import EXAMPLE_QUESTIONS, empty_filter, interpret_question, request_answer


FIRST_URL = "https://first.invalid/private-path?tenant=private-one"
pytestmark = pytest.mark.usefixtures("isolated_brief_api")
different_service = pytest.mark.parametrize("second_url", [
    FIRST_URL.replace("first.invalid", "second.invalid"),
    FIRST_URL.replace("private-path", "private-other"),
    FIRST_URL.replace("private-one", "private-two"),
    FIRST_URL + "/",
], ids=["host", "path", "query", "query-trailing-slash"])


@pytest.fixture(autouse=True)
def configure_first_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", FIRST_URL)


def test_retry_requires_the_same_failure_recipient_and_available_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    session = BriefSession()
    disclosed = DisclosedRecipient(BriefRequest("first").cache_key[1])
    with patch("iff.briefing.generate_brief", side_effect=OpenAIError("fixture")) as generate:
        failed = session.request("first")
        assert failed.failure_id is not None
        session.request("second")
        with pytest.raises(BriefRetryUnavailable):
            session.retry("second", failure_id=failed.failure_id, disclosed=disclosed)
        with monkeypatch.context() as changed:
            changed.setenv("OPENAI_BASE_URL", FIRST_URL.replace("private-path", "new-path"))
            with pytest.raises(RecipientChanged):
                session.retry("first", failure_id=failed.failure_id, disclosed=disclosed)
        assert session.attempts == 2
        session.attempts = SESSION_LIMIT
        with pytest.raises(BriefLimitReached):
            session.retry("first", failure_id=failed.failure_id, disclosed=disclosed)
        assert session.request("first") == failed
        assert session.attempts == SESSION_LIMIT and generate.call_count == 2


def test_overlapping_and_late_retry_clicks_spend_one_attempt() -> None:
    session = BriefSession()
    disclosed = DisclosedRecipient(BriefRequest("same").cache_key[1])
    with patch("iff.briefing.generate_brief", side_effect=OpenAIError("fixture")):
        failed = session.request("same")
    assert failed.failure_id is not None
    started, release = Event(), Event()

    def fail_again(*args, **kwargs):
        started.set()
        assert release.wait(5)
        raise OpenAIError("fixture")

    def retry():
        return session.retry("same", failure_id=failed.failure_id, disclosed=disclosed)

    with patch("iff.briefing.generate_brief", side_effect=fail_again) as generate, ThreadPoolExecutor(1) as pool:
        in_flight = pool.submit(retry)
        try:
            assert started.wait(5)
            with pytest.raises(BriefRetryUnavailable):
                retry()
        finally:
            release.set()
        latest = in_flight.result(timeout=5)
        assert latest.generation_failed and latest.failure_id != failed.failure_id
        with pytest.raises(BriefRetryUnavailable):
            retry()
        assert session.lookup("same") == latest and session.attempts == 2
        generate.assert_called_once()


def test_example_eviction_preserves_live_results_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    session = BriefSession(attempts=SESSION_LIMIT - 3)
    brief = Brief(summary="fixture", findings=[], recommendations=[])
    with (patch("iff.briefing.generate_brief", side_effect=[brief, BriefUnavailable("fixture")]) as generate,
          patch("iff.operator_query.interpret_question", return_value=empty_filter()) as interpret):
        live = session.request("live")
        fallback = session.request("failed")
        assert fallback.generation_failed
        answer = request_answer(session, "live", [], [])
        assert session.attempts == SESSION_LIMIT
        with monkeypatch.context() as offline:
            offline.setenv("OPENAI_API_KEY", "")
            for index in range(EXAMPLE_CACHE_LIMIT + 1):
                session.request(str(index))
                request_answer(session, EXAMPLE_QUESTIONS[0], [], [{"rule": str(index)}], example=True)
            assert session.lookup("0") is None and session.lookup("1") is not None
            assert session.request("0").cached_example
            assert request_answer(session, EXAMPLE_QUESTIONS[0], [], [{"rule": "0"}], example=True).offline
            assert len(session.results) == EXAMPLE_CACHE_LIMIT + 2
            assert len(session.query_results) == EXAMPLE_CACHE_LIMIT + 1

        assert session.lookup("live") == live
        assert session.lookup("failed") == fallback
        assert request_answer(session, "live", [], []) == answer
        assert session.attempts == SESSION_LIMIT
        assert generate.call_count == 2
        interpret.assert_called_once()


@different_service
def test_brief_cache_follows_service_in_and_across_sessions(
    monkeypatch: pytest.MonkeyPatch, second_url: str,
) -> None:
    session = BriefSession()
    reader = BriefSession(attempts=SESSION_LIMIT)
    first = Brief(summary="first", findings=[], recommendations=[])
    second = Brief(summary="second", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", side_effect=[first, second]) as generate:
        original = session.request("{}")
        assert original.brief == first
        monkeypatch.setenv("OPENAI_BASE_URL", second_url)
        assert session.lookup("{}") is None
        with pytest.raises(BriefLimitReached):
            reader.request("{}")
        assert session.request("{}").brief == second
        assert reader.request("{}").brief == second

        monkeypatch.setenv("OPENAI_BASE_URL", FIRST_URL)
        assert session.lookup("{}") == original
        assert session.request("{}") == original
        assert reader.request("{}") == original
        assert generate.call_count == session.attempts == 2
        assert reader.attempts == SESSION_LIMIT
    assert "private-" not in repr(session.results.keys())


@different_service
def test_repeated_question_uses_the_current_service_cache(
    monkeypatch: pytest.MonkeyPatch, second_url: str,
) -> None:
    session = BriefSession()
    first, second = empty_filter(), empty_filter(time_min_ns=1)
    with patch("iff.operator_query.interpret_question", side_effect=[first, second]) as interpret:
        for url, expected in [(FIRST_URL, first), (second_url, second), (FIRST_URL, first)]:
            monkeypatch.setenv("OPENAI_BASE_URL", url)
            assert request_answer(session, "private-question", [], []).filters == expected
        assert interpret.call_count == session.attempts == 2
    assert "private-" not in repr(session.query_results.keys())


@pytest.mark.parametrize("query", ["", "?tenant=private-one"])
def test_equivalent_base_urls_share_results_but_distinct_paths_do_not(
    monkeypatch: pytest.MonkeyPatch, query: str,
) -> None:
    session = BriefSession()
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://first.invalid/v1{query}")
    response = Brief(summary="fixture", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", return_value=response) as generate:
        original = session.request("{}")
        monkeypatch.setenv("OPENAI_BASE_URL", f"https://FIRST.invalid:443/v1/{query}#section")
        monkeypatch.setenv("OPENAI_API_KEY", "rotated-key")
        assert session.lookup("{}") == original
        assert BriefSession().request("{}") == original
        monkeypatch.setenv("OPENAI_BASE_URL", f"https://first.invalid/v1//{query}")
        assert session.lookup("{}") is None
        generate.assert_called_once()


def test_settings_changed_before_cache_fill_do_not_charge_or_cache_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    request = BriefRequest("{}")
    reserve = Mock()
    monkeypatch.setenv("OPENAI_BASE_URL", "https://second.invalid/v1")
    response = Brief(summary="first", findings=[], recommendations=[])
    with patch("iff.briefing.generate_brief", return_value=response) as generate:
        with pytest.raises(BriefUnavailable):
            request.fetch(reserve)
        reserve.assert_not_called()
        generate.assert_not_called()
        monkeypatch.setenv("OPENAI_BASE_URL", FIRST_URL)
        assert request.fetch(reserve).brief == response
        reserve.assert_called_once()


@pytest.mark.parametrize("send", [generate_brief, interpret_question])
def test_destination_change_before_dispatch_blocks_the_client(
    monkeypatch: pytest.MonkeyPatch, send: Callable[..., object],
) -> None:
    service = configured_service("private-key")
    assert service is not None and "private-" not in repr(service)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://second.invalid/v1")
    with patch("iff.ai_client.DefaultHttpxClient") as transport, pytest.raises(OpenAIError) as error:
        send("fixture", service=service)
    transport.assert_not_called()
    assert "private-" not in str(error.value)
