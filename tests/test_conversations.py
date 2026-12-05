"""對話 CRUD。"""

from __future__ import annotations


def test_create_and_list_conversations(auth_client):
    created = auth_client.post("/api/conversations", json={"title": "測試對話"})
    assert created.status_code == 201
    conversation = created.get_json()
    assert conversation["title"] == "測試對話"
    assert conversation["message_count"] == 0

    listed = auth_client.get("/api/conversations").get_json()
    assert len(listed["conversations"]) == 1
    assert listed["conversations"][0]["id"] == conversation["id"]


def test_get_conversation_detail(make_conversation, auth_client):
    conversation = make_conversation()
    response = auth_client.get(f"/api/conversations/{conversation['id']}")
    assert response.status_code == 200
    body = response.get_json()
    assert body["conversation"]["id"] == conversation["id"]
    assert body["messages"] == []


def test_get_unknown_conversation_returns_404(auth_client):
    assert auth_client.get("/api/conversations/nope").status_code == 404


def test_delete_conversation(auth_client):
    conversation = auth_client.post("/api/conversations", json={}).get_json()
    deleted = auth_client.delete(f"/api/conversations/{conversation['id']}")
    assert deleted.status_code == 200
    assert deleted.get_json()["ok"] is True

    assert auth_client.get(f"/api/conversations/{conversation['id']}").status_code == 404
    assert auth_client.get("/api/conversations").get_json()["conversations"] == []


def test_delete_unknown_conversation_returns_404(auth_client):
    assert auth_client.delete("/api/conversations/nope").status_code == 404
