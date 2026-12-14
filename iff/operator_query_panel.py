from collections.abc import Sequence
from html import escape

import streamlit as st
from openai import OpenAIError
from pydantic import ValidationError

from .ai_disclosure import REVIEW_RECIPIENT, RecipientChanged, show_recipient_notice
from .briefing import BriefUnavailable
from .briefing_session import BriefLimitReached, BriefSession, SESSION_LIMIT
from .events import Event
from .operator_query import EXAMPLE_QUESTIONS, OfflineQuestionUnavailable, query_service, request_answer, verify_answer
from .rule_engine import Alert


def _clear_question_history() -> None:
    st.session_state.operator_question = ""
    st.session_state.operator_example = EXAMPLE_QUESTIONS[0]
    st.session_state.pop("operator_answer", None)
    st.session_state.pop("operator_answer_question", None)
    st.session_state.brief_session.query_results.clear()
    st.session_state.operator_query_notice = "이 세션의 질문 기록을 지웠습니다."


def render_operator_query(events: Sequence[Event], alerts: Sequence[Alert]) -> None:
    with st.container(border=True, key="operator_query"):
        st.subheader("운용자 질문")
        st.caption("LLM은 조회 필터만 해석합니다. 답변은 조회된 로그를 코드로 구성하고 문장별 근거를 검증합니다.")
        if "brief_session" not in st.session_state:
            st.session_state.brief_session = BriefSession()
        session = st.session_state.brief_session
        cleared = st.button(
            "이 세션의 질문 기록 지우기", key="operator_query_clear", type="tertiary", on_click=_clear_question_history,
            help="이 앱 세션의 입력 중인 질문, 이전 질문·답변과 질문 캐시를 지웁니다.",
        )
        if not events:
            if cleared:
                st.info(st.session_state.operator_query_notice)
            st.caption("조회할 이벤트가 없습니다. 공격 재생을 진행하세요.")
            return
        button_key = "operator_query_submit"
        disclosed = show_recipient_notice(
            button_key,
            "‘질문 조회’에서 외부 요청이 필요하면 입력한 질문을 AI 서비스로 보냅니다. "
            "‘예시 답변 보기’는 앱 안에서 처리합니다.",
        )
        initial_question = "" if st.session_state.get("operator_query_notice") else EXAMPLE_QUESTIONS[0]
        st.session_state.setdefault("operator_question", initial_question)
        question = st.text_input("질문", key="operator_question", max_chars=500, autocomplete="off").strip()
        clicked = st.button("질문 조회", key=button_key, type="primary", disabled=not question)
        example = st.selectbox("검증된 캐시 예시 질문", EXAMPLE_QUESTIONS, key="operator_example")
        use_example = st.button("예시 답변 보기", key="operator_example_submit")
        if clicked or use_example:
            requested = example if use_example else question
            notice = None
            try:
                with st.spinner("필터 검증 및 로그 조회 중…"):
                    st.session_state.operator_answer = request_answer(
                        session, requested, events, alerts, example=use_example, disclosed=disclosed,
                    )
                st.session_state.operator_answer_question = requested
            except RecipientChanged:
                notice = REVIEW_RECIPIENT
            except OfflineQuestionUnavailable:
                notice = "오프라인에서 이 질문을 조회할 수 없습니다. 목록에서 예시 질문을 고른 뒤 ‘예시 답변 보기’를 누르세요."
            except BriefLimitReached:
                notice = f"이 세션의 외부 요청 {SESSION_LIMIT}회를 모두 사용했습니다. 캐시된 질문이나 예시 답변은 계속 조회할 수 있습니다."
            except OpenAIError:
                notice = "OpenAI 요청에 실패했습니다. ‘예시 답변 보기’로 오프라인 예시를 확인할 수 있습니다."
            except (BriefUnavailable, ValidationError):
                notice = "모델 응답을 조회 조건으로 해석할 수 없습니다. 다시 조회하거나 ‘예시 답변 보기’를 선택하세요."
            st.session_state.operator_query_notice = notice
            if notice:
                st.session_state.pop("operator_answer", None)
                st.session_state.pop("operator_answer_question", None)
        st.caption(f"브리핑과 공유하는 세션 요청 {session.attempts}/{SESSION_LIMIT} · 같은 서버·모델·질문·로그는 캐시 재사용")
        if notice := st.session_state.get("operator_query_notice"):
            st.info(notice)
            return
        answer = st.session_state.get("operator_answer")
        if answer is not None and not answer.offline:
            service = query_service()
            if service is None or service.cache_key != getattr(answer, "service_key", None):
                st.info("AI 설정이 변경되어 이전 답변을 숨겼습니다. 질문을 다시 조회하거나 예시 답변을 선택하세요.")
                return
        if answer is None:
            answer = request_answer(session, EXAMPLE_QUESTIONS[0], events, alerts, example=True)
            st.caption(f"기본 예시 · {EXAMPLE_QUESTIONS[0]}")
        else:
            st.text(f"조회한 질문 · {st.session_state.operator_answer_question}")
        checks = verify_answer(answer, events, alerts)
        source = "오프라인 예시" if answer.offline else "LLM 해석"
        st.markdown(f'<span class="console-badge neutral">{source} · 판정 무관 · '
                    f'근거 검증 {sum(checks)}/{len(checks)}</span>', unsafe_allow_html=True)
        if answer.offline:
            st.caption("캐시 예시 · 현재 엔진 로그로 생성·재검증 · 외부 호출 없음")
        st.caption("룰 조회는 경보의 타임스탬프 근거 후보를 반환합니다. 같은 시각의 이벤트는 후보가 중복될 수 있습니다.")
        if not answer.sentences:
            st.info("현재 필터에 해당하는 로그가 없습니다.")
        for sentence, valid in zip(answer.sentences, checks):
            text = escape(sentence.text)
            if not valid:
                text = f'<span class="brief-unverified"><s>{text}</s> · 근거 없음</span>'
            st.markdown(f'<div class="brief-finding">{text}</div>', unsafe_allow_html=True)
            st.caption(" · ".join(sentence.evidence_event_ids))
        with st.expander("적용한 JSON 필터"):
            st.code(answer.filters.model_dump_json(indent=2), language="json", wrap_lines=True)
