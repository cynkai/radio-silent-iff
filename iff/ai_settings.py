"""Resolve the AI settings shared by the interface and the HTTP client."""
import os
import re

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
    """Return the configured endpoint only if its origin can be shown to the user."""
    value = _configured_value("OPENAI_BASE_URL", when_missing="https://api.openai.com/v1")
    if not isinstance(value, str):
        return None
    try:
        url = httpx.URL(value)
        # Reading host also validates the IDNA decoding used during SDK requests.
        if url.scheme not in {"http", "https"} or not url.host:
            return None
    except (httpx.InvalidURL, UnicodeError):
        return None
    if not re.fullmatch(rb"[a-zA-Z0-9._:-]+", url.raw_host):
        return None
    if url.port is not None and not 1 <= url.port <= 65535:
        return None
    return url


def ai_requests_enabled(api_key: str) -> bool:
    return bool(api_key) and configured_base_url() is not None
