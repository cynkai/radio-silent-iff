from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

import pytest
from openai import OpenAIError

from iff import briefing_session
from iff.ai_disclosure import DisclosedRecipient
from iff.briefing import Brief, BriefRequest
from iff.briefing_session import SESSION_LIMIT, BriefSession


class ObservedCache(dict):
    """Synchronize tests at the second cache miss without timing sleeps."""

    def __init__(self):
        super().__init__()
        self.misses = 0
        self.second_miss = Event()

    def __contains__(self, key):
        hit = super().__contains__(key)
        if not hit:
            self.misses += 1
            if self.misses == 2:
                self.second_miss.set()
        return hit


@pytest.mark.parametrize(("attempts", "fails"), [
    (0, False), (SESSION_LIMIT - 1, False), (0, True),
], ids=["success", "last-attempt", "failure"])
def test_overlapping_questions_share_one_attempt(attempts: int, fails: bool) -> None:
    started, cache = Event(), ObservedCache()
    failure = OpenAIError("private provider error")

    def generate() -> str:
        started.set()
        assert cache.second_miss.wait(5)
        if fails:
            raise failure
        return "shared"

    session = BriefSession(attempts=attempts, query_results=cache)
    duplicate = Mock(return_value="duplicate")
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(session.request_query, "same", generate, service_key="fixture")
        assert started.wait(5)
        if fails:
            with pytest.raises(briefing_session.QueryNotCompleted) as error:
                session.request_query("same", duplicate, service_key="fixture")
            assert first.exception(timeout=5) is failure
            assert "private" not in str(error.value) and not session.query_results
        else:
            assert session.request_query("same", duplicate, service_key="fixture") == "shared"
            assert first.result(timeout=5) == "shared"
    duplicate.assert_not_called()
    assert session.attempts == attempts + 1
    if fails:
        assert session.request_query("same", lambda: "recovered", service_key="fixture") == "recovered"
        assert session.attempts == attempts + 2


def test_clearing_in_flight_question_preserves_new_submission() -> None:
    cache = ObservedCache()
    session = BriefSession(query_results=cache)
    started, release = Event(), Event()

    def generate() -> str:
        started.set()
        assert release.wait(5)
        return "discarded"

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(session.request_query, "same", generate, service_key="fixture")
        try:
            assert started.wait(5)
            duplicate = pool.submit(session.request_query, "same", lambda: "duplicate", service_key="fixture")
            assert cache.second_miss.wait(5)
            session.clear_queries()
            with pytest.raises(briefing_session.QueryCleared):
                duplicate.result(timeout=2)
            assert session.request_query("same", lambda: "fresh", service_key="fixture") == "fresh"
        finally:
            release.set()
        with pytest.raises(briefing_session.QueryCleared):
            first.result(timeout=5)
    assert list(session.query_results.values()) == ["fresh"]
    assert session.attempts == 2


@pytest.mark.usefixtures("isolated_brief_api")
def test_delayed_cache_read_cannot_replace_successful_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    session = BriefSession()
    disclosed = DisclosedRecipient(BriefRequest("same").cache_key[1])
    recovered = Brief(summary="recovered", findings=[], recommendations=[])
    fetched, release = Event(), Event()
    original_fetch = BriefRequest.fetch

    def delayed_fetch(request, reserve):
        result = original_fetch(request, reserve)
        if not fetched.is_set():
            fetched.set()
            assert release.wait(5)
        return result

    with (patch.object(BriefRequest, "fetch", delayed_fetch),
          patch("iff.briefing.generate_brief", side_effect=[OpenAIError("fixture"), recovered]) as generate,
          ThreadPoolExecutor(1) as pool):
        delayed = pool.submit(session.request, "same")
        try:
            assert fetched.wait(5)
            failed = session.request("same")
            assert failed.failure_id is not None
            result = session.retry("same", failure_id=failed.failure_id, disclosed=disclosed)
            assert result.brief == recovered
        finally:
            release.set()
        assert delayed.result(timeout=5) == session.lookup("same") == result
        assert generate.call_count == session.attempts == 2
