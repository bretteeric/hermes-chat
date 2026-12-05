"""登入／session 相關的小工具與裝飾器。"""

from __future__ import annotations

import hmac
from functools import wraps

from flask import current_app, jsonify, redirect, request, session, url_for


def is_logged_in() -> bool:
    return session.get("auth") is True


def check_password(password: str | None) -> bool:
    """固定時間比較，避免密碼長度／內容從時間差外洩。"""
    expected = current_app.config.get("APP_PASSWORD") or ""
    if not expected:
        return False
    return hmac.compare_digest((password or "").encode("utf-8"), expected.encode("utf-8"))


def _safe_next(target: str | None) -> str | None:
    """只允許站內相對路徑，避免 open redirect。"""
    if not target:
        return None
    if not target.startswith("/") or target.startswith("//"):
        return None
    return target


def login_required(view):
    """頁面用：未登入導向 /login。"""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_logged_in():
            return redirect(url_for("chat.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapped


def api_login_required(view):
    """API 用：未登入一律 401 JSON（不回 302，前端才不會拿到 HTML）。"""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_logged_in():
            return (
                jsonify({"error": "unauthorized", "message": "請先登入"}),
                401,
            )
        return view(*args, **kwargs)

    return wrapped


__all__ = [
    "is_logged_in",
    "check_password",
    "login_required",
    "api_login_required",
    "_safe_next",
]
