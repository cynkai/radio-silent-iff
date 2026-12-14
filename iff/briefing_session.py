from dataclasses import dataclass, field
from collections.abc import Callable
from hashlib import sha256
from threading import Condition
from typing import Final, TypeVar

from .ai_disclosure import DisclosedRecipient
from .briefing import BriefRequest, BriefResult


SESSION_LIMIT: Final = 5
EXAMPLE_CACHE_LIMIT: Final = 128
_CacheKey = tuple[str, str | None]  # context digest, service digest (None for local examples)
_Result = TypeVar("_Result")
# Waiting releases the lock. Keep generation and Streamlit calls outside it.
_ledger_lock = Condition()


def _store_result(cache: dict[_CacheKey, _Result], key: _CacheKey, result: _Result) -> None:
    # Only local examples can be recreated without risking a new external request.
    if key[1] is None and len(cache) >= EXAMPLE_CACHE_LIMIT:
        examples = [entry for entry in cache if entry[1] is None]
        if len(examples) >= EXAMPLE_CACHE_LIMIT:
            del cache[examples[0]]
    cache[key] = result


class BriefLimitReached(RuntimeError):
    pass


class BriefRetryUnavailable(RuntimeError):
    """This failure is no longer current or its retry is already in progress."""


class QueryCleared(RuntimeError):
    """The question belongs to a history that the user cleared."""


class QueryNotCompleted(RuntimeError):
    """The other submission failed. Do not retry or retain its exception."""


@dataclass(slots=True)
class _PendingQuery:
    result: str | None = None


@dataclass(slots=True)  # mutable on purpose: the session ledger is updated in place
class BriefSession:
    """Mutable session ledger: reserve each uncached attempt before external I/O."""
    attempts: int = 0
    results: dict[_CacheKey, BriefResult] = field(default_factory=dict)
    query_results: dict[_CacheKey, str] = field(default_factory=dict)
    query_generation: int = field(default=0, init=False)
    _pending_queries: dict[_CacheKey, _PendingQuery] = field(default_factory=dict, init=False, repr=False)
    _pending_retries: set[str] = field(default_factory=set, init=False, repr=False)

    def reserve(self) -> None:
        with _ledger_lock:
            if self.attempts >= SESSION_LIMIT:
                raise BriefLimitReached
            self.attempts += 1

    def clear_queries(self) -> None:
        with _ledger_lock:
            self.query_generation += 1
            self.query_results.clear()
            self._pending_queries.clear()
            _ledger_lock.notify_all()

    def request_query(self, context: str, generate: Callable[[], str], *,
                      service_key: str | None, generation: int | None = None) -> str:
        key = (sha256(context.encode()).hexdigest(), service_key)
        with _ledger_lock:
            if generation is None:
                generation = self.query_generation
            if generation != self.query_generation:
                raise QueryCleared
            if key in self.query_results:
                return self.query_results[key]
            pending = self._pending_queries.get(key)
            if pending is not None:
                _ledger_lock.wait_for(lambda: self._pending_queries.get(key) is not pending)
                if generation != self.query_generation:
                    raise QueryCleared
                if pending.result is None:
                    raise QueryNotCompleted
                return pending.result
            if service_key is not None:
                self.reserve()
            pending = self._pending_queries[key] = _PendingQuery()

        try:
            result = generate()
            with _ledger_lock:
                if generation != self.query_generation:
                    raise QueryCleared
                _store_result(self.query_results, key, result)
                pending.result = result
                return result
        finally:
            with _ledger_lock:
                # A new submission of the same question may already be running after a clear.
                if self._pending_queries.get(key) is pending:
                    del self._pending_queries[key]
                    _ledger_lock.notify_all()

    def lookup(self, context: str) -> BriefResult | None:
        return self.results.get(BriefRequest(context).cache_key)

    def request(self, context: str, *, disclosed: DisclosedRecipient | None = None) -> BriefResult:
        request = BriefRequest(context)
        if disclosed is not None:
            _, service_key = request.cache_key
            disclosed.check(service_key)
        with _ledger_lock:
            if request.cache_key in self.results:
                return self.results[request.cache_key]
        result = request.fetch(self.reserve)
        with _ledger_lock:
            # A delayed cache read must not replace a completed session retry.
            if request.cache_key not in self.results:
                _store_result(self.results, request.cache_key, result)
            return self.results[request.cache_key]

    def retry(self, context: str, *, failure_id: str, disclosed: DisclosedRecipient) -> BriefResult:
        request = BriefRequest(context)
        disclosed.check(request.cache_key[1])
        with _ledger_lock:
            previous = self.results.get(request.cache_key)
            if (not failure_id or previous is None or previous.failure_id != failure_id
                    or failure_id in self._pending_retries):
                raise BriefRetryUnavailable
            self._pending_retries.add(failure_id)
        try:
            result = request.retry(self.reserve)
            with _ledger_lock:
                self.results[request.cache_key] = result
            return result
        finally:
            with _ledger_lock:
                self._pending_retries.remove(failure_id)
