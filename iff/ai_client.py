"""Keep AI requests on the origin configured for this client."""
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from openai import DefaultHttpxClient, OpenAI, OpenAIError

from .ai_settings import configured_base_url, normalize_api_key


def _origin(url: httpx.URL) -> tuple[str, bytes, int | None]:
    port = url.port
    if port is None:
        port = {"http": 80, "https": 443}.get(url.scheme)
    return url.scheme, url.raw_host, port


@contextmanager
def open_ai_client(api_key: str, *, expected_url: httpx.URL | None = None) -> Iterator[OpenAI]:
    key = normalize_api_key(api_key)
    if not key:
        raise OpenAIError("AI request blocked because the API key is unusable")
    url = configured_base_url()
    if url is None or (expected_url is not None and url != expected_url):
        raise OpenAIError("AI request blocked because the configured destination is unavailable")
    with DefaultHttpxClient() as http_client:
        client = OpenAI(api_key=key, base_url=url, timeout=20.0, max_retries=0, http_client=http_client)
        configured_origin = _origin(url)

        def check_origin(request: httpx.Request) -> None:
            if _origin(request.url) != configured_origin:
                raise OpenAIError("AI request blocked because the destination origin changed")

        # HTTPX runs request hooks before each transport call, including redirects.
        http_client.event_hooks["request"].append(check_origin)
        yield client
