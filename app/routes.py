"""Controller 層：HTML 頁面 + JSON API（含 SSE 串流代理）。"""

from __future__ import annotations

import json
import logging

from flask import (
    Blueprint,
    Response,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    stream_with_context,
    url_for,
)

from . import db, hermes
from .auth import _safe_next, api_login_required, check_password, is_logged_in, login_required

bp = Blueprint("chat", __name__)
log = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 20000


# ----------------------------------------------------------------------
# 頁面
# ----------------------------------------------------------------------
@bp.get("/login")
def login():
    if is_logged_in():
        return redirect(url_for("chat.index"))
    return render_template(
        "login.html",
        app_title=current_app.config["APP_TITLE"],
        error=None,
        next_url=_safe_next(request.args.get("next")) or "",
    )


@bp.post("/login")
def login_post():
    password = request.form.get("password") or ""
    next_url = _safe_next(request.form.get("next"))
    if not check_password(password):
        return (
            render_template(
                "login.html",
                app_title=current_app.config["APP_TITLE"],
                error="密碼不正確，請再試一次。",
                next_url=next_url or "",
            ),
            401,
        )
    session.clear()
    session.permanent = True
    session["auth"] = True
    return redirect(next_url or url_for("chat.index"))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("chat.login"))


@bp.get("/")
@login_required
def index():
    return render_template("index.html", app_title=current_app.config["APP_TITLE"])


# ----------------------------------------------------------------------
# 對話 API
# ----------------------------------------------------------------------
@bp.get("/api/conversations")
@api_login_required
def api_list_conversations():
    return jsonify({"conversations": db.list_conversations()})


@bp.post("/api/conversations")
@api_login_required
def api_create_conversation():
    payload = request.get_json(silent=True) or {}
    title = payload.get("title")
    if title is not None and not isinstance(title, str):
        return jsonify({"error": "invalid_request", "message": "title 必須是字串"}), 400
    conversation = db.create_conversation((title or "").strip()[:60] or None)
    return jsonify(conversation), 201


@bp.get("/api/conversations/<conversation_id>")
@api_login_required
def api_get_conversation(conversation_id: str):
    conversation = db.get_conversation(conversation_id)
    if not conversation:
        return jsonify({"error": "not_found", "message": "找不到這個對話"}), 404
    return jsonify(
        {"conversation": conversation, "messages": db.list_messages(conversation_id)}
    )


@bp.delete("/api/conversations/<conversation_id>")
@api_login_required
def api_delete_conversation(conversation_id: str):
    if not db.delete_conversation(conversation_id):
        return jsonify({"error": "not_found", "message": "找不到這個對話"}), 404
    return jsonify({"ok": True, "id": conversation_id})


# ----------------------------------------------------------------------
# 訊息（SSE 串流代理）
# ----------------------------------------------------------------------
def _sse(event: dict) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


def _persist_assistant(conversation_id: str, parts: list[str]) -> int | None:
    text = "".join(parts).strip()
    if not text:
        return None
    message_id = db.add_message(conversation_id, "assistant", text)
    db.touch_conversation(conversation_id)
    return message_id


@bp.post("/api/conversations/<conversation_id>/messages")
@api_login_required
def api_send_message(conversation_id: str):
    conversation = db.get_conversation(conversation_id)
    if not conversation:
        return jsonify({"error": "not_found", "message": "找不到這個對話"}), 404

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "invalid_request", "message": "需要 JSON body"}), 400
    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        return jsonify({"error": "invalid_request", "message": "content 不可為空"}), 400
    content = content.strip()
    if len(content) > MAX_MESSAGE_CHARS:
        return (
            jsonify(
                {
                    "error": "too_long",
                    "message": f"訊息超過 {MAX_MESSAGE_CHARS} 字元上限",
                }
            ),
            400,
        )

    db.add_message(conversation_id, "user", content)
    history = db.list_messages(conversation_id)

    messages: list[dict] = []
    system_prompt = current_app.config.get("HERMES_SYSTEM_PROMPT")
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    # Hermes 的 chat/completions 是 stateless：每次都送完整歷史。
    messages.extend({"role": m["role"], "content": m["content"]} for m in history)

    def generate():
        parts: list[str] = []
        error: str | None = None
        try:
            for event in hermes.stream_chat(messages, session_id=conversation_id):
                kind = event.get("type")
                if kind == "delta":
                    parts.append(event.get("text", ""))
                elif kind == "error":
                    # 先記下來，等串流結束後統一送出一次帶 message_id 的 error，
                    # 避免前端收到重複的錯誤事件。
                    error = event.get("message") or "Hermes 回應失敗"
                    break
                elif kind == "tool":
                    event = {
                        "type": "tool",
                        "label": event.get("label") or hermes.DEFAULT_TOOL_LABEL,
                    }
                yield _sse(event)
        except GeneratorExit:
            # 使用者按「停止」／關掉分頁：留下已收到的部分回覆。
            _persist_assistant(conversation_id, parts)
            raise
        except Exception:
            log.exception("處理串流時發生未預期錯誤")
            yield _sse({"type": "error", "message": "伺服器內部錯誤，請稍後再試。"})
            return

        if error:
            message_id = _persist_assistant(conversation_id, parts)
            yield _sse({"type": "error", "message": error, "message_id": message_id})
            return

        message_id = _persist_assistant(conversation_id, parts)
        if message_id is None:
            yield _sse({"type": "error", "message": "Hermes 沒有回傳任何內容，請再試一次。"})
            return
        yield _sse({"type": "done", "message_id": message_id})

    response = Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",  # 告訴 nginx 不要緩衝 SSE
        },
    )
    response.direct_passthrough = False
    return response
