from collections.abc import Sequence

import streamlit as st

from .ai_disclosure import REVIEW_RECIPIENT, RecipientChanged, show_recipient_notice
from .briefing import BriefResult, BriefUnavailable, build_context, event_id, verify_brief
from .briefing_session import BriefLimitReached, BriefRetryUnavailable, BriefSession, SESSION_LIMIT
from .console_style import render_finding, render_reference
from .events import Event
from .rule_engine import Alert


def _select_evidence(index: int) -> None:
    st.session_state.event_selection = index


def render_briefing(events: Sequence[Event], alerts: Sequence[Alert], *,
                    key: str = "situation_briefing", show_example: bool = True) -> None:
    with st.container(border=True, key=key):
        st.subheader("상황 브리핑")
        if not events:
            st.caption("표시된 이벤트가 없습니다. 재생 후 브리핑을 확인하세요.")
            return
        if "brief_session" not in st.session_state:
            st.session_state.brief_session = BriefSession()
        session = st.session_state.brief_session
        context = build_context(events, alerts)
        result = session.lookup(context)
        button_key = f"{key}_generate"
        disclosed = show_recipient_notice(
            button_key,
            "새 브리핑을 AI 서비스에 요청할 때는 이벤트 ID, 기체 ID, 거절 단계와 "
            "경보 규칙, 심각도, 근거 이벤트 ID를 보냅니다.",
        )
        st.caption(f"세션 외부 요청 {session.attempts}/{SESSION_LIMIT} · 예시와 캐시 조회는 횟수에서 제외")
        generate = st.button("브리핑 생성", key=button_key)
        retry_id = None
        if result is not None and result.failure_id is not None:
            st.warning("AI 브리핑 생성에 실패해 예시를 표시합니다. "
                       "‘브리핑 생성’을 다시 누르면 추가 요청 없이 이 예시를 보여 줍니다.")
            at_limit = session.attempts >= SESSION_LIMIT
            if at_limit:
                st.caption("세션의 외부 요청 한도를 모두 사용해 다시 요청할 수 없습니다.")
            else:
                st.caption("다시 요청하면 성공 여부와 관계없이 1회를 사용하며 결과는 이 세션에만 반영됩니다.")
            if st.button("브리핑 다시 요청 · 1회 사용", key=f"{key}_retry_{result.failure_id}", disabled=at_limit):
                retry_id = result.failure_id
        if generate or retry_id is not None:
            try:
                with st.spinner("경보 해석 중…"):
                    if retry_id is not None:
                        session.retry(context, failure_id=retry_id, disclosed=disclosed)
                    else:
                        session.request(context, disclosed=disclosed)
            except (RecipientChanged, BriefUnavailable):
                st.info(REVIEW_RECIPIENT)
                return
            except BriefRetryUnavailable:
                st.info("이전 요청이 처리 중이거나 결과가 변경되어 추가로 요청하지 않았습니다.")
                return
            except BriefLimitReached:
                st.info(f"세션의 외부 요청 {SESSION_LIMIT}회를 모두 사용했습니다. 캐시된 브리핑은 계속 볼 수 있습니다.")
                if not show_example:
                    return
            else:
                st.rerun()
        if result is None:
            if not show_example:
                st.caption("브리핑 생성 버튼을 누르면 현재 결과를 해석합니다.")
                return
            result = BriefResult.example()
        verified = verify_brief(result.brief, events, alerts)
        source = "캐시된 예시" if result.cached_example else "LLM 생성"
        st.markdown(f'<span class="console-badge neutral">{source} · 판정에 관여하지 않음 · '
                    f'근거 검증 {verified.passed}/{verified.total} 통과</span>', unsafe_allow_html=True)
        if result.cached_example:
            st.caption("seed=42 전체 기록으로 만든 오프라인 예시입니다. "
                       "현재 표시 로그로 근거를 다시 검증했습니다.")
        st.caption("요약·권고는 해석이며 근거 검증 집계에 포함되지 않습니다.")
        st.text(result.brief.summary)
        indices = {event_id(event): index for index, event in enumerate(events)}
        for number, item in enumerate(verified.findings):
            finding = item.finding
            render_finding(finding.text, valid=item.status == "통과")
            with st.container(horizontal=True):
                for evidence in dict.fromkeys(finding.evidence_event_ids):
                    # Only local identifiers belong in Markdown-capable button labels and keys.
                    if evidence not in indices:
                        render_reference(evidence)
                        continue
                    evidence_key = (f"brief_evidence_{number}_{evidence}" if show_example
                                    else f"{key}_evidence_{number}_{evidence}")
                    st.button(evidence, key=evidence_key, type="tertiary",
                              help="이벤트 상세 패널에서 근거 보기",
                              on_click=_select_evidence, args=(indices[evidence],))
        with st.expander("운용자 검토 권고"):
            for recommendation in result.brief.recommendations:
                st.text(recommendation)
