"""SSE streaming relay, usage extraction and incomplete-stream handling.

Client-disconnect (status 499) behavior is difficult to trigger reliably via
Starlette's in-process TestClient (the response is consumed to completion) and
is therefore not covered here.
"""
from __future__ import annotations

from conftest import GATEWAY_MODEL, UPSTREAM_MODEL, sse_event, sse_response


def _data_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("data:")]


def _completed_rows(env, expected: int = 1) -> list[dict]:
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    return env.request_rows("status > 0", order="id")


def _sse_chunks():
    return [
        {
            "id": "chatcmpl-stream-1",
            "object": "chat.completion.chunk",
            "created": 1700000000,
            "model": UPSTREAM_MODEL,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": "Hel"},
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chatcmpl-stream-1",
            "object": "chat.completion.chunk",
            "created": 1700000000,
            "model": UPSTREAM_MODEL,
            "choices": [
                {"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}
            ],
        },
        {
            "id": "chatcmpl-stream-1",
            "object": "chat.completion.chunk",
            "created": 1700000000,
            "model": UPSTREAM_MODEL,
            "choices": [],
            "usage": {"prompt_tokens": 7, "completion_tokens": 5, "total_tokens": 12},
        },
    ]


def test_streaming_relays_sse_records_usage_and_requests_include_usage(env):
    acct = env.add_active_account("Streaming", api_key="sk-stream-key-111")
    chunks = _sse_chunks()
    upstream_bytes = b"".join(sse_event(c) for c in chunks) + sse_event("[DONE]")
    env.transport.handler = lambda rec: sse_response(body=upstream_bytes)

    result = env.chat_stream(
        env.chat_body(
            model=GATEWAY_MODEL,
            messages=[{"role": "user", "content": "stream please"}],
            stream=True,
            temperature=0.4,
        )
    )
    assert result.status == 200, result.text
    assert "text/event-stream" in result.headers.get("content-type", "")
    assert "no-cache" in result.headers.get("cache-control", "").lower()

    expected_lines = _data_lines(upstream_bytes.decode())
    assert _data_lines(result.text) == expected_lines
    assert "[DONE]" in result.text
    assert "Hel" in result.text
    assert "lo" in result.text

    # Upstream request shape: streaming forced with include_usage=true.
    assert env.transport.call_count == 1
    req = env.transport.requests[0]
    assert req.url == "http://127.0.0.1:9001/v1/chat/completions"
    assert req.authorization == "Bearer sk-stream-key-111"
    assert "text/event-stream" in req.headers.get("accept", "")
    sent = req.json
    assert sent["model"] == UPSTREAM_MODEL
    assert sent["stream"] is True
    assert sent["stream_options"]["include_usage"] is True
    assert sent["temperature"] == 0.4

    rows = _completed_rows(env)
    row = rows[0]
    assert row["kind"] == "gateway"
    assert row["model"] == GATEWAY_MODEL
    assert row["upstream_model"] == UPSTREAM_MODEL
    assert row["account_id"] == acct["id"]
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["input_tokens"] == 7
    assert row["output_tokens"] == 5
    assert row["attempts"] == 1
    assert row["error_code"] is None
    assert row["error"] is None
    assert row["duration_ms"] > 0
    assert env.pending_requests() == 0

    attempts = env.attempt_rows()
    assert len(attempts) == 1
    assert attempts[0]["request_id"] == row["id"]
    assert attempts[0]["status"] == 200
    assert attempts[0]["attempt"] == 1

    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200
    assert acct_row["last_success_at"] is not None

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["total_requests"] == 1
    assert state["stats"]["successful_requests"] == 1
    assert state["stats"]["total_tokens"] == 12


def test_streaming_preserves_other_stream_options(env):
    env.add_active_account("Stream Options")
    env.transport.handler = lambda rec: sse_response()

    result = env.chat_stream(
        env.chat_body(
            stream=True,
            stream_options={"include_usage": False, "custom_flag": "keep-me"},
        )
    )
    assert result.status == 200, result.text
    sent = env.transport.requests[0].json
    assert sent["stream"] is True
    assert sent["stream_options"]["include_usage"] is True
    assert sent["stream_options"]["custom_flag"] == "keep-me"
    _completed_rows(env)


def test_incomplete_stream_eof_without_done_relays_data_but_records_502(env):
    acct = env.add_active_account("Incomplete Stream")
    partial = b"".join(sse_event(c) for c in _sse_chunks()[:2])  # no usage, no [DONE]
    env.transport.handler = lambda rec: sse_response(body=partial)

    result = env.chat_stream(env.chat_body(stream=True))
    # HTTP status was already committed as 200 when streaming started; data is
    # still relayed to the client.
    assert result.status == 200
    assert "data:" in result.text
    assert "Hel" in result.text
    assert "[DONE]" not in result.text

    rows = _completed_rows(env)
    row = rows[0]
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["error_code"] == "stream_incomplete"
    assert row["error"]
    assert row["attempts"] == 1
    assert row["account_id"] == acct["id"]
    assert env.pending_requests() == 0
    assert env.count("upstream_attempts") == 1

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["total_requests"] == 1
    assert state["stats"]["failed_requests"] == 1
    assert state["stats"]["successful_requests"] == 0
    assert state["stats"]["http_5xx_errors"] == 1
    assert state["stats"]["success_rate"] == 0.0
