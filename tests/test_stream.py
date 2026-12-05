"""串流 API：事件格式、累積落庫、上游錯誤轉換。"""

from __future__ import annotations

import json

from app import db, hermes
from conftest import parse_sse


def _fake_stream(chunks, captured):
    def fake(messages, session_id=None, session_key=None):
        captured["messages"] = messages
        captured["session_id"] = session_id
        for chunk in chunks:
            yield chunk

    return fake


def test_stream_deltas_tool_and_persist(auth_client, make_conversation, app, monkeypatch):
    conversation = make_conversation()
    captured: dict = {}
    monkeypatch.setattr(
        hermes,
        "stream_chat",
        _fake_stream(
            [
                {"type": "delta", "text": "你好"},
                {"type": "tool", "label": "正在查詢客戶資料"},
                {"type": "delta", "text": "，世界"},
            ],
            captured,
        ),
    )

    response = auth_client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "哈囉"},
    )
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/event-stream")

    events = parse_sse(response.get_data(as_text=True))
    assert [event["type"] for event in events] == ["delta", "tool", "delta", "done"]
    assert events[1]["label"] == "正在查詢客戶資料"
    assert isinstance(events[-1]["message_id"], int)

    with app.app_context():
        messages = db.list_messages(conversation["id"])
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "哈囉"
    assert messages[1]["content"] == "你好，世界"

    # 送給 Hermes 的內容：完整歷史，且帶同一段 session id
    assert captured["messages"] == [{"role": "user", "content": "哈囉"}]
    assert captured["session_id"] == conversation["id"]


def test_second_turn_sends_full_history(auth_client, make_conversation, app, monkeypatch):
    conversation = make_conversation()
    captured: dict = {}

    monkeypatch.setattr(
        hermes,
        "stream_chat",
        _fake_stream([{"type": "delta", "text": "第一回"}], captured),
    )
    auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "第一問"}
    )

    monkeypatch.setattr(
        hermes,
        "stream_chat",
        _fake_stream([{"type": "delta", "text": "第二回"}], captured),
    )
    auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "第二問"}
    )

    assert captured["messages"] == [
        {"role": "user", "content": "第一問"},
        {"role": "assistant", "content": "第一回"},
        {"role": "user", "content": "第二問"},
    ]


def test_first_user_message_sets_conversation_title(auth_client, make_conversation, app, monkeypatch):
    conversation = make_conversation()
    captured: dict = {}
    monkeypatch.setattr(
        hermes, "stream_chat", _fake_stream([{"type": "delta", "text": "ok"}], captured)
    )

    auth_client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "幫我查一下 Northwind 的客戶"},
    )

    with app.app_context():
        stored = db.get_conversation(conversation["id"])
    assert stored["title"].startswith("幫我查一下")


def test_upstream_error_becomes_error_event(auth_client, make_conversation, app, monkeypatch):
    conversation = make_conversation()
    captured: dict = {}
    monkeypatch.setattr(
        hermes,
        "stream_chat",
        _fake_stream(
            [
                {"type": "delta", "text": "收到一半"},
                {"type": "error", "message": "Hermes 認證失敗（401）"},
            ],
            captured,
        ),
    )

    response = auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "hi"}
    )
    events = parse_sse(response.get_data(as_text=True))

    assert [event["type"] for event in events] == ["delta", "error"]
    assert "401" in events[-1]["message"]

    # 已收到的部分回覆仍會落庫，使用者重新整理不會整段消失
    with app.app_context():
        messages = db.list_messages(conversation["id"])
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == "收到一半"


def test_upstream_error_without_content_persists_nothing(
    auth_client, make_conversation, app, monkeypatch
):
    conversation = make_conversation()
    captured: dict = {}
    monkeypatch.setattr(
        hermes,
        "stream_chat",
        _fake_stream([{"type": "error", "message": "boom"}], captured),
    )

    response = auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "hi"}
    )
    events = parse_sse(response.get_data(as_text=True))
    assert events == [{"type": "error", "message": "boom", "message_id": None}]

    with app.app_context():
        messages = db.list_messages(conversation["id"])
    assert [m["role"] for m in messages] == ["user"]


def test_empty_content_rejected(auth_client, make_conversation):
    conversation = make_conversation()
    response = auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "   "}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_request"


def test_unknown_conversation_returns_404(auth_client):
    response = auth_client.post("/api/conversations/does-not-exist/messages", json={"content": "hi"})
    assert response.status_code == 404


def test_streaming_api_requires_login(client):
    response = client.post("/api/conversations/whatever/messages", json={"content": "hi"})
    assert response.status_code == 401
    assert not response.get_data(as_text=True).startswith("data:")


def test_system_prompt_prepended(auth_client, make_conversation, app, monkeypatch):
    app.config["HERMES_SYSTEM_PROMPT"] = "你是小艾"
    conversation = make_conversation()
    captured: dict = {}
    monkeypatch.setattr(
        hermes, "stream_chat", _fake_stream([{"type": "delta", "text": "ok"}], captured)
    )

    auth_client.post(
        f"/api/conversations/{conversation['id']}/messages", json={"content": "hi"}
    )
    assert captured["messages"][0] == {"role": "system", "content": "你是小艾"}
    assert json.dumps(captured["messages"], ensure_ascii=False).count("小艾") == 1
