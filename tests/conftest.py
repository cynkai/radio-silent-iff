import os
from collections.abc import Iterator

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from iff import briefing


@pytest.fixture(autouse=True)
def isolate_local_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL", "OPENAI_CUSTOM_HEADERS",
        "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_ADMIN_KEY", "OPENAI_WEBHOOK_SECRET",
        "SSL_CERT_FILE", "SSL_CERT_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    # urllib also recognizes mixed-case proxy names on case-sensitive systems.
    for name in tuple(os.environ):
        if name.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}:
            monkeypatch.delenv(name)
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
    rtt_ns=None, decision="REJECT", reject_stage="FORMAT", scenario="fixture", note=note,
) for note in st.session_state.get("event_notes", [""])]
render_operator_query([] if st.session_state.get("hide_events") else events, st.session_state.get("fixture_alerts", []))
''').run()
