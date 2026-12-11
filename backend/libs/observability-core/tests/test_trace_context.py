from observability_core.trace_context import deserialize_trace_context, w3c_carrier


def test_message_context_keeps_only_w3c_trace_headers() -> None:
    value = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert w3c_carrier({"traceparent": value, "authorization": "unrelated"}) == {
        "traceparent": value
    }
    assert deserialize_trace_context(value) == {"traceparent": value}
