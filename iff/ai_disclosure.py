"""Describe the configured AI recipient before a user submits data."""
from .ai_settings import _setting, configured_base_url


def recipient_notice() -> str:
    if not _setting("OPENAI_API_KEY"):
        return "현재 외부 AI 요청이 꺼져 있습니다."

    url = configured_base_url()
    if url is None:
        return "설정된 전송 주소를 사용할 수 없어 외부 AI 요청이 꺼져 있습니다."
    # netloc contains only the ASCII host and optional port, including IPv6 brackets.
    return f"설정된 전송 주소는 `{url.scheme}://{url.netloc.decode('ascii')}`입니다."
