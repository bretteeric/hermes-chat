"""Hermes API client：呼叫 OpenAI 相容的 /v1/chat/completions，解析 SSE，
並把上游事件正規化成前端固定吃的四種事件：

    {"type": "delta", "text": "..."}
    {"type": "tool",  "label": "..."}
    {"type": "error", "message": "..."}
    （done 由 routes 落庫後自行產生）
"""

from __future__ import annotations

import json
import logging
from typing import Iterator

import requests
from flask import current_app

log = logging.getLogger(__name__)

TOOL_EVENT = "hermes.tool.progress"
DEFAULT_TOOL_LABEL = "正在執行工具…"


# ----------------------------------------------------------------------
# SSE 解析
# ----------------------------------------------------------------------
def iter_sse(lines: Iterator[str]) -> Iterator[tuple[str, str]]:
    """把 SSE 文字行轉成 (event, data) 序列。

    遵循 SSE 基本規則：`event:` 設定事件名稱、`data:` 可多行（以 \\n 串接）、
    空行代表一個事件結束、`:` 開頭是註解。
    """
    event_name: str | None = None
    data_lines: list[str] = []

    for raw in lines:
        if raw is None:
            continue
        line = raw.rstrip("\r")
        if line == "":
            if data_lines:
                yield (event_name or "message", "\n".join(data_lines))
            event_name, data_lines = None, []
            continue
        if line.startswith(":"):
            continue

        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value.strip()
        elif field == "data":
            data_lines.append(value)
        # id / retry 對這個代理沒有用途，忽略。

    if data_lines:  # 上游沒有以空行收尾時，補送最後一個事件
        yield (event_name or "message", "\n".join(data_lines))


def _safe_json(text: str):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _clip(value: str, limit: int = 60) -> str:
    """壓成單行並截斷，避免工具參數（含換行的指令）把 chip 撐爆。"""
    compact = " ".join(str(value).split())
    return compact[:limit].strip()


def _tool_label(payload) -> str:
    """從 Hermes 的工具進度事件裡抽出人看得懂的標籤。"""
    if isinstance(payload, str):
        return _clip(payload) or DEFAULT_TOOL_LABEL
    if not isinstance(payload, dict):
        return DEFAULT_TOOL_LABEL

    for key in ("label", "title", "message", "summary", "name", "tool_name"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return _clip(value)

    tool_name = None
    tool = payload.get("tool")
    if isinstance(tool, str) and tool.strip():
        tool_name = _clip(tool)
    elif isinstance(tool, dict):
        for key in ("label", "name", "title"):
            value = tool.get(key)
            if isinstance(value, str) and value.strip():
                tool_name = _clip(value)
                break

    detail = None
    args = payload.get("arguments") or payload.get("input") or payload.get("args")
    if isinstance(args, dict):
        for key in ("query", "q", "path", "url", "command", "customer_id"):
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                detail = _clip(value, 45)
                break

    if tool_name and detail:
        return f"{tool_name}：{detail}"
    if tool_name:
        return tool_name
    if detail:
        return f"{DEFAULT_TOOL_LABEL.rstrip('…')}：{detail}"
    return DEFAULT_TOOL_LABEL


def normalise(event_name: str, data: str) -> list[dict]:
    """單一上游 SSE 事件 → 0..n 個前端事件。"""
    if data is None:
        return []
    text = data.strip()
    if not text or text == "[DONE]":
        return []

    payload = _safe_json(text)
    if payload is None:
        # 不是 JSON 的 data（某些代理會直接回純文字），當成 delta 處理。
        return [{"type": "delta", "text": data}]

    if event_name == TOOL_EVENT or "tool" in (event_name or ""):
        return [{"type": "tool", "label": _tool_label(payload)}]

    if isinstance(payload, dict) and payload.get("error"):
        error = payload["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        return [{"type": "error", "message": message or "Hermes 回傳錯誤"}]

    events: list[dict] = []
    choices = payload.get("choices") if isinstance(payload, dict) else None
    for choice in choices or []:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta") or choice.get("message") or {}
        content = delta.get("content")
        if isinstance(content, list):  # 少數實作用 content parts
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        if isinstance(content, str) and content:
            events.append({"type": "delta", "text": content})
    return events


# ----------------------------------------------------------------------
# 上游呼叫
# ----------------------------------------------------------------------
def _error_detail(response: requests.Response, limit: int = 300) -> str:
    try:
        chunks = []
        for chunk in response.iter_content(chunk_size=512):
            chunks.append(chunk)
            if sum(len(c) for c in chunks) >= 1024:
                break
        body = b"".join(chunks).decode("utf-8", errors="replace")
    except Exception:  # 讀不到 body 不影響錯誤處理
        return ""
    body = " ".join(body.split())
    return body[:limit]


def _status_message(status_code: int) -> str:
    return {
        400: "Hermes 認為請求格式有誤（400）。",
        401: "Hermes 認證失敗（401），請確認 API_SERVER_KEY 是否正確。",
        403: "Hermes 拒絕存取（403）。",
        404: "Hermes API 路徑不存在（404），請確認 HERMES_URL 是否含 /v1。",
        429: "Hermes 目前忙碌（429），請稍後再試。",
        500: "Hermes 內部錯誤（500）。",
        502: "Hermes 上游閘道錯誤（502）。",
        503: "Hermes 暫時無法服務（503）。",
        504: "Hermes 上游逾時（504）。",
    }.get(status_code, f"Hermes 回應 HTTP {status_code}。")


def stream_chat(
    messages: list[dict],
    session_id: str | None = None,
    session_key: str | None = None,
) -> Iterator[dict]:
    """送出對話並逐個 yield 正規化事件。任何失敗都轉成 error 事件，不拋例外。"""
    cfg = current_app.config
    url = f"{cfg['HERMES_URL']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['API_SERVER_KEY']}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if session_id:
        headers["X-Hermes-Session-Id"] = str(session_id)
    session_key = session_key or cfg.get("HERMES_SESSION_KEY")
    if session_key:
        headers["X-Hermes-Session-Key"] = str(session_key)

    body = {
        "model": cfg["HERMES_MODEL"],
        "messages": messages,
        "stream": True,
    }

    log.info("呼叫 Hermes：%s（messages=%d）", url, len(messages))
    try:
        response = requests.post(
            url,
            headers=headers,
            json=body,
            stream=True,
            timeout=(cfg["HERMES_CONNECT_TIMEOUT"], cfg["HERMES_TIMEOUT"]),
        )
    except requests.Timeout:
        yield {
            "type": "error",
            "message": f"連線 Hermes 逾時（超過 {cfg['HERMES_TIMEOUT']} 秒），請稍後再試。",
        }
        return
    except requests.RequestException as exc:
        log.warning("連線 Hermes 失敗：%s", type(exc).__name__)
        yield {
            "type": "error",
            "message": f"無法連線到 Hermes（{type(exc).__name__}），請確認 API server 是否在跑。",
        }
        return

    try:
        if response.status_code != 200:
            detail = _error_detail(response)
            message = _status_message(response.status_code)
            if detail:
                message = f"{message} 上游訊息：{detail}"
            yield {"type": "error", "message": message}
            return

        try:
            for event_name, data in iter_sse(response.iter_lines(decode_unicode=True)):
                for event in normalise(event_name, data):
                    yield event
        except requests.Timeout:
            yield {"type": "error", "message": "Hermes 串流讀取逾時，回覆可能不完整。"}
        except requests.RequestException as exc:
            log.warning("Hermes 串流中斷：%s", type(exc).__name__)
            yield {
                "type": "error",
                "message": f"Hermes 串流中斷（{type(exc).__name__}），回覆可能不完整。",
            }
    finally:
        try:
            response.close()
        except Exception:
            pass
