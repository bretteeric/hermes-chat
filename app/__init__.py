"""Application factory。

啟動時會檢查必要設定（API_SERVER_KEY / APP_PASSWORD / HERMES_URL），
缺了就丟 RuntimeError 並把原因寫清楚，不會用空 key 硬跑。
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from flask import Flask, jsonify, request

from config import Config

from . import db

log = logging.getLogger(__name__)


def create_app(config: Config | None = None) -> Flask:
    cfg = config or Config()

    missing = cfg.missing_required()
    if missing:
        raise RuntimeError(
            "hermes-chat 設定不完整，無法啟動：\n- " + "\n- ".join(missing)
        )

    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )

    app.config.update(cfg.as_dict())
    app.config.update(
        SECRET_KEY=cfg.SECRET_KEY or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=cfg.SESSION_COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=cfg.SESSION_HOURS),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )
    app.json.ensure_ascii = False

    if not cfg.SECRET_KEY:
        log.warning(
            "未設定 SECRET_KEY，已使用隨機臨時金鑰；重啟後所有 session 會失效。"
            "正式環境請在環境變數設定固定值。"
        )

    db.init_db(app.config["DB_PATH"])

    from .routes import bp

    app.register_blueprint(bp)

    # ------------------------------------------------------------------
    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'self'",
        )
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found", "message": "找不到資源"}), 404
        return "找不到頁面", 404

    @app.errorhandler(413)
    def too_large(_error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "too_large", "message": "訊息內容過大"}), 413
        return "內容過大", 413

    @app.get("/healthz")
    def healthz():
        return jsonify({"status": "ok"})

    return app


__all__ = ["create_app"]
