from dataclasses import dataclass, field
from collections.abc import Callable
from hashlib import sha256
from typing import Final, TypeVar

from .ai_disclosure import DisclosedRecipient
from .briefing import BriefRequest, BriefResult


SESSION_LIMIT: Final = 5
EXAMPLE_CACHE_LIMIT: Final = 128
_CacheKey = tuple[str, str | None]  # context digest, service digest (None for local examples)
_Result = TypeVar("_Result")


def _store_result(cache: dict[_CacheKey, _Result], key: _CacheKey, result: _Result) -> None:
    # Only local examples can be recreated without risking a new external request.
    if key[1] is None and len(cache) >= EXAMPLE_CACHE_LIMIT:
        examples = [entry for entry in cache if entry[1] is None]
        if len(examples) >= EXAMPLE_CACHE_LIMIT:
            del cache[examples[0]]
    cache[key] = result


class BriefLimitReached(RuntimeError):
    pass


@dataclass(slots=True)  # mutable on purpose: the session ledger is updated in place
class BriefSession:
    """Mutable session ledger: reserve each uncached attempt before external I/O."""
    attempts: int = 0
    results: dict[_CacheKey, BriefResult] = field(default_factory=dict)
    query_results: dict[_CacheKey, str] = field(default_factory=dict)

    def reserve(self) -> None:
        if self.attempts >= SESSION_LIMIT:
            raise BriefLimitReached
        self.attempts += 1

    def request_query(self, context: str, generate: Callable[[], str], *, service_key: str | None) -> str:
        key = (sha256(context.encode()).hexdigest(), service_key)
        if key not in self.query_results:
            if service_key is not None:
                self.reserve()
            _store_result(self.query_results, key, generate())
        return self.query_results[key]

    def lookup(self, context: str) -> BriefResult | None:
        return self.results.get(BriefRequest(context).cache_key)

    def request(self, context: str, *, disclosed: DisclosedRecipient | None = None) -> BriefResult:
        request = BriefRequest(context)
        if disclosed is not None:
            _, service_key = request.cache_key
            disclosed.check(service_key)
        if request.cache_key not in self.results:
            _store_result(self.results, request.cache_key, request.fetch(self.reserve))
        return self.results[request.cache_key]
