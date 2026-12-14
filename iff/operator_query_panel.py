import json
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from typing import Literal

import streamlit as st
from openai import OpenAIError
from pydantic import ValidationError

from .ai_disclosure import DisclosedRecipient, REVIEW_RECIPIENT, RecipientChanged, show_recipient_notice
from .briefing import BriefUnavailable
from .briefing_session import BriefLimitReached, BriefSession, QueryCleared, QueryNotCompleted, SESSION_LIMIT
from .events import Event
from .operator_query import (EXAMPLE_QUESTIONS, OfflineQuestionUnavailable, QueryAnswer, has_question_text,
                             query_records, query_service, request_answer, verify_answer)
from .rule_engine import Alert


@dataclass(slots=True)
class _QueryResult:
    question: str | None = None
    answer: QueryAnswer | None = None
    records_key: str | None = None
    notice: str | None = None
    notice_scope: Literal["request", "session", "clear"] = "request"
    service_key: str | None = None


def _records_key(events: Sequence[Event], alerts: Sequence[Alert]) -> str:
    records = json.dumps(query_records(events, alerts), sort_keys=True)
    return sha256(records.encode()).hexdigest()


def _show_previous_notice(result: _QueryResult, events: Sequence[Event], alerts: Sequence[Alert]) -> None:
    # A session may still hold a notice from before its scope was recorded.
    scope = getattr(result, "notice_scope", None)
    if scope is None or scope == "clear":
        return
    if scope == "request":
        service = query_service()
        if result.service_key != (service.cache_key if service else None):
            st.info("AI 설정이 변경되어 이전 조회 안내를 숨겼습니다. 질문을 다시 조회하거나 예시 답변을 선택하세요.")
            return
        if result.records_key != _records_key(events, alerts):
            st.info("표시 중인 기록이 바뀌어 이전 조회 안내를 숨겼습니다. 질문을 다시 조회하거나 예시 답변을 선택하세요.")
            return
    st.info(result.notice)


def _remember_inputs() -> None:
    # Streamlit removes widget keys when the panel is temporarily hidden.
    st.session_state.operator_inputs = (st.session_state.operator_question, st.session_state.operator_example)


def _clear_question_history() -> None:
    st.session_state.brief_session.clear_queries()
    st.session_state.operator_question = ""
    st.session_state.operator_example = EXAMPLE_QUESTIONS[0]
    _remember_inputs()
    st.session_state.operator_query_result = _QueryResult(
        notice="이 세션의 질문 기록을 지웠습니다.", notice_scope="clear",
    )


def _submit_question(session: BriefSession, question: str, events: Sequence[Event], alerts: Sequence[Alert], *,
                     example: bool, disclosed: DisclosedRecipient, generation: int) -> _QueryResult | None:
    # Each submission owns its display object. A clear or newer click detaches it.
    if generation != session.query_generation:
        return None
    result = _QueryResult(notice="질문을 조회하고 있습니다.", service_key=disclosed.service_key)
    st.session_state.operator_query_result = result
    result.records_key = _records_key(events, alerts)
    try:
        result.answer = request_answer(session, question, events, alerts, example=example,
                                       disclosed=disclosed, generation=generation)
    except QueryCleared:
        return None
    except RecipientChanged:
        result.notice = REVIEW_RECIPIENT
        result.notice_scope = "session"
    except OfflineQuestionUnavailable:
        result.service_key = None
        result.notice = "직전 질문은 오프라인에서 조회할 수 없었습니다. 목록에서 예시 질문을 고른 뒤 ‘예시 답변 보기’를 누르세요."
    except BriefLimitReached:
        result.notice_scope = "session"
        result.notice = f"이 세션의 외부 요청 {SESSION_LIMIT}회를 모두 사용했습니다. 캐시된 질문이나 예시 답변은 계속 조회할 수 있습니다."
    except QueryNotCompleted:
        result.notice = "같은 질문의 조회가 완료되지 않았습니다. 다시 조회하거나 예시 답변을 선택하세요."
    except OpenAIError:
        result.notice = "OpenAI 요청에 실패했습니다. ‘예시 답변 보기’로 오프라인 예시를 확인할 수 있습니다."
    except (BriefUnavailable, ValidationError):
        result.notice = "모델 응답을 조회 조건으로 해석할 수 없습니다. 다시 조회하거나 ‘예시 답변 보기’를 선택하세요."
    else:
        result.question = question
        result.notice = None
    return result


def render_operator_query(events: Sequence[Event], alerts: Sequence[Alert]) -> None:
    with st.container(border=True, key="operator_query"):
        st.subheader("운용자 질문")
        st.caption("LLM은 조회 필터만 해석합니다. 답변은 조회된 로그를 코드로 구성하고 문장별 근거를 검증합니다.")
        if "brief_session" not in st.session_state:
            st.session_state.brief_session = BriefSession()
        session = st.session_state.brief_session
        generation = session.query_generation
        cleared = st.button(
            "이 세션의 질문 기록 지우기", key="operator_query_clear", type="tertiary", on_click=_clear_question_history,
            help="이 앱 세션의 입력 중인 질문, 이전 질문·답변과 질문 캐시를 지웁니다.",
        )
        result = st.session_state.get("operator_query_result", _QueryResult())
        if not events:
            if cleared:
                st.info(result.notice)
            st.caption("조회할 이벤트가 없습니다. 공격 재생을 진행하세요.")
            return
        button_key = "operator_query_submit"
        disclosed = show_recipient_notice(
            button_key,
            "‘질문 조회’에서 외부 요청이 필요하면 입력한 질문을 AI 서비스로 보냅니다. "
            "‘예시 답변 보기’는 앱 안에서 처리합니다.",
        )
        draft, choice = st.session_state.get("operator_inputs", (EXAMPLE_QUESTIONS[0], EXAMPLE_QUESTIONS[0]))
        st.session_state.setdefault("operator_question", draft)
        st.session_state.setdefault("operator_example", choice)
        question = st.text_input("질문", key="operator_question", max_chars=500, autocomplete="off",
                                 on_change=_remember_inputs).strip()
        clicked = st.button("질문 조회", key=button_key, type="primary", disabled=not has_question_text(question))
        example = st.selectbox("검증된 캐시 예시 질문", EXAMPLE_QUESTIONS, key="operator_example",
                               on_change=_remember_inputs)
        use_example = st.button("예시 답변 보기", key="operator_example_submit")
        submitted = not cleared and (clicked or use_example)
        if submitted:
            requested = example if use_example else question
            with st.spinner("필터 검증 및 로그 조회 중…"):
                result = _submit_question(session, requested, events, alerts, example=use_example,
                                          disclosed=disclosed, generation=generation)
            if result is None or st.session_state.operator_query_result is not result:
                return
        st.caption(f"브리핑과 공유하는 세션 요청 {session.attempts}/{SESSION_LIMIT} · 같은 서버·모델·질문·로그는 캐시 재사용")
        if result.notice:
            if submitted or cleared:
                st.info(result.notice)
            else:
                _show_previous_notice(result, events, alerts)
            return
        answer = result.answer
        if answer is not None and not answer.offline:
            service = query_service()
            if service is None or service.cache_key != getattr(answer, "service_key", None):
                st.info("AI 설정이 변경되어 이전 답변을 숨겼습니다. 질문을 다시 조회하거나 예시 답변을 선택하세요.")
                return
        if answer is None:
            try:
                answer = request_answer(session, EXAMPLE_QUESTIONS[0], events, alerts, example=True,
                                        generation=generation)
            except QueryCleared:
                return
            st.caption(f"기본 예시 · {EXAMPLE_QUESTIONS[0]}")
        elif not submitted and getattr(result, "records_key", None) != _records_key(events, alerts):
            st.info("표시 중인 기록이 바뀌어 이전 답변을 숨겼습니다. 질문을 다시 조회하거나 예시 답변을 선택하세요.")
            return
        else:
            st.text(f"조회한 질문 · {result.question}")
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
