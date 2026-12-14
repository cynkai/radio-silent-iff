"""Resolve the AI settings shared by the interface and the HTTP client."""
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

import httpx
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


def _configured_value(name: str, *, when_missing: str = "") -> object:
    try:
        value = st.secrets.get(name)
    except StreamlitSecretNotFoundError as error:
        # Streamlit also uses this exception for malformed TOML and invalid secret mounts.
        if error.error_id != "no-secrets-found":
            return ""
        value = None
    except (OSError, ValueError):
        # A secret may also fail when Streamlit exports it to the environment (e.g. NUL).
        return ""
    return os.environ.get(name, when_missing) if value is None else value


def normalize_api_key(value: str) -> str:
    """Return a trimmed, printable ASCII credential or an empty string for offline mode."""
    key = value.strip()
    if key == "YOUR_API_KEY" or not key.isascii() or not key.isprintable():
        return ""
    return key


def _setting(name: str, default: str = "") -> str:
    value = _configured_value(name)
    if not isinstance(value, str):
        return default
    if name == "OPENAI_API_KEY":
        return normalize_api_key(value)
    return value.strip() or default


def configured_base_url() -> httpx.URL | None:
    """Require a displayable origin and no credentials in the URL authority."""
    value = _configured_value("OPENAI_BASE_URL", when_missing="https://api.openai.com/v1")
    if not isinstance(value, str):
        return None
    try:
        url = httpx.URL(value)
        # Reading host also validates the IDNA decoding used during SDK requests.
        # URL credentials make HTTPX replace the selected API key with Basic auth.
        if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
            return None
    except (httpx.InvalidURL, UnicodeError):
        return None
    if not re.fullmatch(rb"[a-zA-Z0-9._:-]+", url.raw_host):
        return None
    if url.port is not None and not 1 <= url.port <= 65535:
        return None
    return url


def split_gateway_url(url: httpx.URL) -> tuple[httpx.URL, bytes | None]:
    """Give the SDK a path it can extend without appending to a query value."""
    path, separator, query = url.raw_path.partition(b"?")
    if not path.endswith(b"/"):
        path += b"/"
    return url.copy_with(raw_path=path, fragment=None), query if separator else None


@dataclass(frozen=True, slots=True)
class AIService:
    """Validated settings for one request. Only cache_key belongs in a cache or session."""

    model: str
    base_url: httpx.URL = field(repr=False)
    api_key: str = field(repr=False)

    @property
    def cache_key(self) -> str:
        endpoint, query = split_gateway_url(self.base_url)
        identity = [self.model, str(endpoint)]
        if query is not None:
            identity.append(query.decode("ascii"))
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def configured_service(api_key: str) -> AIService | None:
    if not api_key:
        return None
    url = configured_base_url()
    if url is None:
        return None
    return AIService(_setting("OPENAI_MODEL", "gpt-4o-mini"), url, api_key)
