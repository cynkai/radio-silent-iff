from collections.abc import Iterator

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from iff import briefing


@pytest.fixture(autouse=True)
def isolate_local_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setattr(st, "secrets", {})


@pytest.fixture
def isolated_brief_api() -> Iterator[None]:
    briefing._cached_brief.clear()
    yield
    briefing._cached_brief.clear()


@pytest.fixture
def query_panel() -> AppTest:
    return AppTest.from_string('''
import streamlit as st
from iff.events import Event
from iff.operator_query_panel import render_operator_query

st.checkbox("Unrelated control", key="unrelated")
events = [Event(
    ts_ns=1, interrogator_id="fixture", bearing_deg=200., range_m=1.,
    component="C1", unit_id="00000001", epoch=1, nonce_hex="00",
    rtt_ns=None, decision="REJECT", reject_stage="FORMAT", scenario="fixture",
)]
render_operator_query([] if st.session_state.get("hide_events") else events, [])
''').run()
