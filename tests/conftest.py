"""pytest 共用 fixture：完全不吃真的 Hermes API，也不使用真 key。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app  # noqa: E402

TEST_PASSWORD = "test-password-not-real"
TEST_API_KEY = "test-api-key-not-real"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("API_SERVER_KEY", TEST_API_KEY)
    monkeypatch.setenv("APP_PASSWORD", TEST_PASSWORD)
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("HERMES_URL", "http://hermes.test/v1")
    application = create_app()
    application.config.update(TESTING=True)
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def auth_client(client):
    response = client.post("/login", data={"password": TEST_PASSWORD})
    assert response.status_code == 302, "測試用登入應成功"
    return client


@pytest.fixture()
def make_conversation(auth_client):
    def _make(title=None):
        payload = {"title": title} if title else {}
        response = auth_client.post("/api/conversations", json=payload)
        assert response.status_code == 201
        return response.get_json()

    return _make


def parse_sse(text: str) -> list[dict]:
    """把 route 回傳的 SSE 內容 parse 成事件 list。"""
    events = []
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw:
            continue
        events.append(json.loads(raw))
    return events
