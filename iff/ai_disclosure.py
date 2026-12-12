"""Describe the configured AI recipient before a user submits data."""
import os
import re
from typing import Final

import httpx

from .briefing import _setting

_UNKNOWN_RECIPIENT: Final = "설정된 전송 주소를 표시할 수 없습니다."


def recipient_notice() -> str:
    if not _setting("OPENAI_API_KEY"):
        return "현재 외부 AI 요청이 꺼져 있습니다."

    # Reading the key loads Streamlit's top-level secrets into the SDK environment.
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    try:
        url = httpx.URL(base_url)
    except (httpx.InvalidURL, UnicodeError):
        return _UNKNOWN_RECIPIENT

    if url.scheme in {"http", "https"} and re.fullmatch(rb"[a-zA-Z0-9._:-]+", url.raw_host):
        # netloc contains only the ASCII host and optional port, including IPv6 brackets.
        return f"설정된 전송 주소는 `{url.scheme}://{url.netloc.decode('ascii')}`입니다."
    return _UNKNOWN_RECIPIENT
