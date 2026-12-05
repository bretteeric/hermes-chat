"""登入／授權行為。"""

from __future__ import annotations

from conftest import TEST_PASSWORD


def test_index_redirects_to_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_requires_login(client):
    response = client.get("/api/conversations")
    assert response.status_code == 401
    body = response.get_json()
    assert body["error"] == "unauthorized"


def test_api_write_requires_login(client):
    response = client.post("/api/conversations", json={})
    assert response.status_code == 401


def test_login_page_renders(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "請輸入密碼" in response.get_data(as_text=True)


def test_login_wrong_password(client):
    response = client.post("/login", data={"password": "wrong"})
    assert response.status_code == 401
    assert "密碼不正確" in response.get_data(as_text=True)


def test_login_success_then_index(auth_client):
    response = auth_client.get("/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Hermes" in html
    assert "conv-list" in html


def test_login_rejects_open_redirect(client):
    response = client.post(
        "/login",
        data={"password": TEST_PASSWORD, "next": "https://evil.example/"},
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_logout_clears_session(auth_client):
    response = auth_client.post("/logout")
    assert response.status_code == 302
    assert auth_client.get("/api/conversations").status_code == 401
