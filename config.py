"""集中設定：全部從環境變數讀取，並提供啟動時檢查。

原則：
- 不在這個檔案（或任何其他檔案）寫死 API_SERVER_KEY 等憑證。
- 每次 `Config()` 都重新讀環境變數，測試可以放心 monkeypatch。
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


class Config:
    """執行期設定物件。"""

    def __init__(self) -> None:
        # --- Hermes 上游 ---
        self.HERMES_URL = (os.environ.get("HERMES_URL") or "http://127.0.0.1:8642/v1").rstrip("/")
        self.API_SERVER_KEY = (os.environ.get("API_SERVER_KEY") or "").strip()
        self.HERMES_MODEL = (os.environ.get("HERMES_MODEL") or "hermes-agent").strip()
        # 長任務可能 1–3 分鐘，讀取逾時預設 600 秒（gunicorn timeout 另設 900 秒）。
        self.HERMES_TIMEOUT = max(60, _env_int("HERMES_TIMEOUT", 600))
        self.HERMES_CONNECT_TIMEOUT = max(3, _env_int("HERMES_CONNECT_TIMEOUT", 10))
        self.HERMES_SYSTEM_PROMPT = (os.environ.get("HERMES_SYSTEM_PROMPT") or "").strip()

        # --- 網站本身 ---
        self.APP_PASSWORD = os.environ.get("APP_PASSWORD") or ""
        self.SECRET_KEY = os.environ.get("SECRET_KEY") or ""
        self.DB_PATH = os.environ.get("DB_PATH") or str(BASE_DIR / "data" / "hermes_chat.db")
        self.APP_TITLE = (os.environ.get("APP_TITLE") or "Hermes 聊天").strip()
        self.SESSION_HOURS = max(1, _env_int("SESSION_HOURS", 12))
        self.SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
        self.PORT = _env_int("PORT", 8000)
        self.HERMES_SESSION_KEY = (os.environ.get("HERMES_SESSION_KEY") or "").strip()

    # ------------------------------------------------------------------
    def problems(self) -> list[str]:
        """回傳啟動前必須解決的問題（空 list 表示可以啟動）。"""
        issues: list[str] = []
        if not self.API_SERVER_KEY:
            issues.append(
                "缺少 API_SERVER_KEY：Hermes API server 的 Bearer key，"
                "請從環境變數或 .env 提供（不可寫進程式碼）。"
            )
        if not self.APP_PASSWORD:
            issues.append("缺少 APP_PASSWORD：網站登入密碼，請從環境變數或 .env 提供。")
        if not self.HERMES_URL.startswith(("http://", "https://")):
            issues.append(f"HERMES_URL 格式不正確：{self.HERMES_URL!r}")
        if not self.SECRET_KEY:
            issues.append(
                "缺少 SECRET_KEY：session 簽章金鑰；開發時會自動產生臨時金鑰，"
                "正式環境請設定固定值，否則重啟後所有人要重新登入。"
            )
        return issues

    def missing_required(self) -> list[str]:
        """只挑「沒有就完全不能跑」的問題（SECRET_KEY 可退化處理）。"""
        return [p for p in self.problems() if not p.startswith("缺少 SECRET_KEY")]

    def as_dict(self) -> dict:
        """轉成 Flask app.config 可用的 dict（只含大寫設定）。"""
        return {name: getattr(self, name) for name in dir(self) if name.isupper()}
