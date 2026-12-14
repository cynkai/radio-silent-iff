"""Keep AI requests on the configured origin and validate completion responses."""
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from openai import DefaultHttpxClient, OpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessageParam
from openai.types.shared_params import ResponseFormatJSONSchema

from .ai_settings import configured_base_url, normalize_api_key, split_gateway_url


class BriefUnavailable(RuntimeError):
    """Missing credentials or an unusable model response."""


def request_completion_text(
    client: OpenAI, *, model: str, messages: list[ChatCompletionMessageParam],
    response_format: ResponseFormatJSONSchema,
) -> str:
    try:
        response = client.chat.completions.create(model=model, messages=messages, response_format=response_format)
    except ValueError:
        # JSON decoding also raises plain ValueError for integers over Python's digit limit.
        raise BriefUnavailable("Unreadable AI response") from None

    # A gateway can return HTTP 200 with plain text or a partial completion.
    choices = getattr(response, "choices", None)
    if not isinstance(choices, list) or not choices:
        raise BriefUnavailable("Missing completion choices")
    choice = choices[0]
    if getattr(choice, "finish_reason", None) != "stop":
        raise BriefUnavailable("Incomplete model response")
    message = getattr(choice, "message", None)
    content = getattr(message, "content", None)
    if getattr(message, "refusal", None) or not isinstance(content, str) or not content.strip():
        raise BriefUnavailable("Empty or refused model response")
    return content


def _origin(url: httpx.URL) -> tuple[str, bytes, int | None]:
    port = url.port
    if port is None:
        port = {"http": 80, "https": 443}.get(url.scheme)
    return url.scheme, url.raw_host, port


def _use_utf8_for_response_text(response: httpx.Response) -> None:
    # The SDK reads text for gateway errors. Never use a non-text codec from a charset header.
    # HTTPX still parses JSON directly from the response bytes.
    response.encoding = "utf-8"


@contextmanager
def open_ai_client(api_key: str, *, expected_url: httpx.URL | None = None) -> Iterator[OpenAI]:
    key = normalize_api_key(api_key)
    if not key:
        raise OpenAIError("AI request blocked because the API key is unusable")
    url = configured_base_url()
    if url is None or (expected_url is not None and url != expected_url):
        raise OpenAIError("AI request blocked because the configured destination is unavailable")
    try:
        transport = DefaultHttpxClient()
    except (OSError, ValueError, httpx.InvalidURL, ImportError):
        # Certificate and proxy setup errors can include local paths or credentials.
        raise OpenAIError("Could not initialize the AI connection") from None
    with transport as http_client:
        endpoint, query = split_gateway_url(url)
        client = OpenAI(api_key=key, base_url=endpoint, timeout=20.0, max_retries=0, http_client=http_client)
        # The pinned SDK merges OPENAI_CUSTOM_HEADERS even with default_headers={}.
        # Discard inherited headers on this client before HTTPX encodes them.
        client._custom_headers = {}
        client.organization = None
        client.project = None
        configured_origin = _origin(url)

        def prepare_destination(request: httpx.Request) -> None:
            if request.url.userinfo or _origin(request.url) != configured_origin:
                raise OpenAIError("AI request blocked because the destination is not allowed")
            # HTTPX carries extensions across redirects. Only the initial URL gets gateway parameters.
            if query is not None and "iff.gateway_query" not in request.extensions:
                request.extensions["iff.gateway_query"] = True
                params = b"&".join(part for part in (query, request.url.query) if part)
                request.url = request.url.copy_with(query=params)

        # HTTPX runs request hooks before each transport call, including redirects.
        http_client.event_hooks["request"].append(prepare_destination)
        http_client.event_hooks["response"].append(_use_utf8_for_response_text)
        yield client
