from streamlit.testing.v1 import AppTest


def test_uncaught_exception_hides_details_from_visitors() -> None:
    marker = "private diagnostic fixture"
    app = AppTest.from_string(f"raise RuntimeError({marker!r})").run()

    (error,) = app.exception
    assert error.message
    assert marker not in error.message
    assert not error.proto.type
    assert not error.stack_trace
