"""Hermes 上游 client 的單元測試（SSE 解析、事件正規化、HTTP 錯誤轉換）。"""

from __future__ import annotations

import json

import requests

from app import hermes


# ----------------------------------------------------------------------
# 假上游
# ----------------------------------------------------------------------
class FakeResponse:
    def __init__(self, status_code=200, lines=None, body=b""):
        self.status_code = status_code
        self._lines = list(lines or [])
        self._body = body
        self.closed = False

    def iter_lines(self, decode_unicode=False, **kwargs):
        for line in self._lines:
            yield line

    def iter_content(self, chunk_size=512, **kwargs):
        if self._body:
            yield self._body

    def close(self):
        self.closed = True


# ----------------------------------------------------------------------
# SSE 解析
# ----------------------------------------------------------------------
def test_iter_sse_basic_and_named_events():
    lines = [
        ": keep-alive",
        "event: hermes.tool.progress",
        'data: {"tool": "search_customers"}',
        "",
        'data: {"choices": []}',
        "",
    ]
    assert list(hermes.iter_sse(lines)) == [
        ("hermes.tool.progress", '{"tool": "search_customers"}'),
        ("message", '{"choices": []}'),
    ]


def test_iter_sse_multiline_data_and_missing_trailing_blank():
    lines = ["data: line1", "data: line2"]
    assert list(hermes.iter_sse(lines)) == [("message", "line1\nline2")]


def test_iter_sse_ignores_comments_and_crlf():
    lines = [": ping\r", "data: hello\r", "\r"]
    assert list(hermes.iter_sse(lines)) == [("message", "hello")]


# ----------------------------------------------------------------------
# 正規化
# ----------------------------------------------------------------------
def test_normalise_delta():
    data = json.dumps({"choices": [{"delta": {"content": "嗨"}}]})
    assert hermes.normalise("message", data) == [{"type": "delta", "text": "嗨"}]


def test_normalise_content_parts():
    data = json.dumps(
        {"choices": [{"delta": {"content": [{"type": "text", "text": "甲"}, {"text": "乙"}]}}]}
    )
    assert hermes.normalise("message", data) == [{"type": "delta", "text": "甲乙"}]


def test_normalise_tool_progress_event():
    data = json.dumps({"tool": "search_customers", "arguments": {"query": "王小明"}})
    events = hermes.normalise("hermes.tool.progress", data)
    assert len(events) == 1
    assert events[0]["type"] == "tool"
    assert "王小明" in events[0]["label"]


def test_normalise_tool_event_without_known_fields():
    events = hermes.normalise("hermes.tool.progress", json.dumps({"whatever": 1}))
    assert events == [{"type": "tool", "label": hermes.DEFAULT_TOOL_LABEL}]


def test_normalise_done_marker_ignored():
    assert hermes.normalise("message", "[DONE]") == []


def test_normalise_plain_text_is_delta():
    assert hermes.normalise("message", "不是 JSON") == [{"type": "delta", "text": "不是 JSON"}]


def test_normalise_error_payload():
    data = json.dumps({"error": {"message": "rate limited"}})
    assert hermes.normalise("message", data) == [{"type": "error", "message": "rate limited"}]


# ----------------------------------------------------------------------
# stream_chat：headers / body / 錯誤轉換（不打真 API）
# ----------------------------------------------------------------------
def test_stream_chat_sends_auth_and_parses_events(app, monkeypatch):
    captured: dict = {}
    response = FakeResponse(
        lines=[
            "event: hermes.tool.progress",
            'data: {"tool": "list_orders"}',
            "",
            'data: {"choices": [{"delta": {"content": "好"}}]}',
            "",
            "data: [DONE]",
            "",
        ]
    )

    def fake_post(url, headers=None, json=None, stream=None, timeout=None):
        captured.update(url=url, headers=headers, body=json, stream=stream, timeout=timeout)
        return response

    monkeypatch.setattr(hermes.requests, "post", fake_post)

    with app.app_context():
        events = list(hermes.stream_chat([{"role": "user", "content": "hi"}], session_id="abc"))

    assert [event["type"] for event in events] == ["tool", "delta"]
    assert captured["url"].endswith("/chat/completions")
    assert captured["headers"]["Authorization"].startswith("Bearer ")
    assert captured["headers"]["X-Hermes-Session-Id"] == "abc"
    assert captured["body"]["stream"] is True
    assert captured["body"]["model"] == "hermes-agent"
    assert captured["stream"] is True
    assert response.closed is True
    # 憑證不可混進事件內容
    assert app.config["API_SERVER_KEY"] not in json.dumps(events, ensure_ascii=False)


def test_stream_chat_maps_401(app, monkeypatch):
    response = FakeResponse(status_code=401, body=b'{"error": "unauthorized"}')
    monkeypatch.setattr(hermes.requests, "post", lambda *a, **kw: response)

    with app.app_context():
        events = list(hermes.stream_chat([{"role": "user", "content": "hi"}]))

    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "401" in events[0]["message"]


def test_stream_chat_maps_500(app, monkeypatch):
    response = FakeResponse(status_code=500, body=b"internal boom")
    monkeypatch.setattr(hermes.requests, "post", lambda *a, **kw: response)

    with app.app_context():
        events = list(hermes.stream_chat([{"role": "user", "content": "hi"}]))

    assert events[0]["type"] == "error"
    assert "500" in events[0]["message"]
    assert "internal boom" in events[0]["message"]


def test_stream_chat_handles_timeout(app, monkeypatch):
    def boom(*args, **kwargs):
        raise requests.Timeout("too slow")

    monkeypatch.setattr(hermes.requests, "post", boom)

    with app.app_context():
        events = list(hermes.stream_chat([{"role": "user", "content": "hi"}]))

    assert events[0]["type"] == "error"
    assert "逾時" in events[0]["message"]


def test_stream_chat_handles_connection_error(app, monkeypatch):
    def boom(*args, **kwargs):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(hermes.requests, "post", boom)

    with app.app_context():
        events = list(hermes.stream_chat([{"role": "user", "content": "hi"}]))

    assert events[0]["type"] == "error"
    assert "無法連線" in events[0]["message"]
