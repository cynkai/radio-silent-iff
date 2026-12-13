"""Bind each AI submission to the recipient shown before the click."""
from dataclasses import dataclass

import streamlit as st

from .ai_settings import _setting, configured_service

REVIEW_RECIPIENT = "전송을 보류했습니다. AI 서버 주소를 확인하고 다시 요청하세요."


class RecipientChanged(RuntimeError):
    """A live request would use a different service from the one shown."""


@dataclass(frozen=True, slots=True)
class DisclosedRecipient:
    service_key: str | None

    def check(self, requested_key: str | None) -> None:
        if requested_key is not None and requested_key != self.service_key:
            raise RecipientChanged


def _recipient() -> tuple[str, str | None]:
    key = _setting("OPENAI_API_KEY")
    if not key:
        return "현재 외부 AI 요청이 꺼져 있습니다.", None

    service = configured_service(key)
    if service is None:
        return "설정된 전송 주소를 사용할 수 없어 외부 AI 요청이 꺼져 있습니다.", None
    url = service.base_url
    # netloc contains only the ASCII host and optional port, including IPv6 brackets.
    return f"설정된 전송 주소는 `{url.scheme}://{url.netloc.decode('ascii')}`입니다.", service.cache_key


def recipient_notice() -> str:
    return _recipient()[0]


def show_recipient_notice(button_key: str, description: str) -> DisclosedRecipient:
    # Streamlit reruns the script on click. The user saw the previous render.
    state_key = f"_disclosed_recipient_{button_key}"
    previous = st.session_state.get(state_key)
    notice, service_key = _recipient()
    if service_key is not None and state_key in st.session_state and previous != service_key:
        # A new model or gateway route can leave the displayed origin unchanged.
        notice = f"AI 전송 설정이 변경됐습니다. {notice}"
    st.caption(f"{description} {notice}")
    st.session_state[state_key] = service_key
    return DisclosedRecipient(service_key if previous == service_key else None)
