from dataclasses import dataclass, field
from collections.abc import Callable
from hashlib import sha256
from typing import Final

from .ai_disclosure import DisclosedRecipient
from .briefing import BriefRequest, BriefResult


SESSION_LIMIT: Final = 5


class BriefLimitReached(RuntimeError):
    pass


@dataclass(slots=True)  # mutable on purpose: the session ledger is updated in place
class BriefSession:
    """Mutable session ledger: reserve each uncached attempt before external I/O."""
    attempts: int = 0
    results: dict[tuple[str, str | None], BriefResult] = field(default_factory=dict)
    query_results: dict[str, str] = field(default_factory=dict)

    def reserve(self) -> None:
        if self.attempts >= SESSION_LIMIT:
            raise BriefLimitReached
        self.attempts += 1

    def request_query(self, context: str, generate: Callable[[], str], *, offline: bool = False) -> str:
        key = sha256(context.encode()).hexdigest()
        if key not in self.query_results:
            if not offline:
                self.reserve()
            self.query_results[key] = generate()
        return self.query_results[key]

    def lookup(self, context: str) -> BriefResult | None:
        return self.results.get(BriefRequest(context).cache_key)

    def request(self, context: str, *, disclosed: DisclosedRecipient | None = None) -> BriefResult:
        request = BriefRequest(context)
        if disclosed is not None:
            _, service_key = request.cache_key
            disclosed.check(service_key)
        if request.cache_key not in self.results:
            self.results[request.cache_key] = request.fetch(self.reserve)
        return self.results[request.cache_key]
