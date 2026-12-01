from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


def test_uncaught_exception_hides_details_from_visitors() -> None:
    marker = "private diagnostic fixture"
    app = AppTest.from_string(f"raise RuntimeError({marker!r})").run()

    (error,) = app.exception
    assert error.message
    assert marker not in error.message
    assert not error.proto.type
    assert not error.stack_trace


@pytest.mark.usefixtures("isolated_brief_api")
def test_ai_transfer_notices_precede_request_buttons() -> None:
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run(timeout=30)
    assert not app.exception
    elements = list(app.main)
    for key, terms in (
        ("situation_briefing_generate", ("OpenAI", "이벤트 ID", "기체 ID", "거절 단계", "경보 규칙", "심각도", "근거 이벤트 ID")),
        ("operator_query_submit", ("OpenAI", "입력한 질문", "예시 답변 보기")),
    ):
        before_button = elements[:elements.index(app.button(key=key))]
        captions = [node.value for node in before_button if node.type == "caption"]
        assert any(all(term in caption for term in terms) for caption in captions), key
