from collections.abc import Iterator

import pytest
from streamlit.testing.v1 import AppTest

from iff import briefing


@pytest.fixture
def isolated_brief_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setattr(briefing.st, "secrets", {})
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
