# hermes-chat

一個給個人／小團隊用的 **Hermes 聊天網站**：繁中深色聊天介面，後端用 Flask 當代理，
以 **server-side Bearer key** 呼叫 Hermes 內建的 OpenAI 相容 API（`/v1/chat/completions`），
支援 **SSE 逐字串流**、**工具執行進度提示**、多對話歷史（SQLite）、單一密碼登入。

> 金鑰只存在伺服器端（環境變數），瀏覽器永遠拿不到 `API_SERVER_KEY`。
> 前端不直連 Hermes，也不開 CORS。

![介面預覽](docs/preview.png)

---

## 1. 架構

```mermaid
flowchart LR
    subgraph Browser["瀏覽器（繁中 UI）"]
        UI["index.html / login.html<br/>static/app.js + style.css"]
    end

    subgraph Flask["Flask 應用（本專案）"]
        R["routes.py<br/>頁面 + JSON API + SSE 代理"]
        A["auth.py<br/>session 單一密碼"]
        H["hermes.py<br/>API client / SSE 解析 / 事件正規化"]
        D["db.py（Repository）<br/>SQLite: conversations, messages"]
    end

    subgraph Upstream["Hermes API server"]
        API["POST /v1/chat/completions<br/>stream=true（SSE）<br/>event: hermes.tool.progress"]
    end

    UI -- "fetch /api/*（session cookie）" --> R
    R --> A
    R --> D
    R --> H
    H -- "Authorization: Bearer API_SERVER_KEY<br/>X-Hermes-Session-Id" --> API
    API -- "data: OpenAI delta<br/>event: hermes.tool.progress" --> H
```

請求流程（送出一則訊息）：

1. `POST /api/conversations/<id>/messages`，body `{"content": "..."}`。
2. 先把使用者訊息寫入 SQLite，再把 **該對話完整歷史**組成 `messages` 陣列（Hermes 是 stateless）。
3. 以 `stream=true` 呼叫 Hermes，附 `X-Hermes-Session-Id: <conversation id>`。
4. 上游 SSE 正規化成四種事件，原樣轉給瀏覽器：
   - `{"type":"delta","text":"..."}`：逐字內容
   - `{"type":"tool","label":"..."}`：工具開始執行的提示
   - `{"type":"error","message":"..."}`：任何上游錯誤／逾時
   - `{"type":"done","message_id":123}`：串流結束且完整回覆已落庫
5. 前端用 `fetch` + `ReadableStream` 讀 SSE，逐字渲染 Markdown；按「停止」用 `AbortController` 中斷。

### 目錄結構

```
hermes-chat/
├── run.py                  # 開發啟動（python run.py）
├── config.py               # 所有設定從環境變數讀，含啟動檢查
├── app/
│   ├── __init__.py         # application factory、安全標頭、healthz
│   ├── auth.py             # 單一密碼、session、login_required / api_login_required
│   ├── hermes.py           # 上游 API client、SSE 解析、事件正規化
│   ├── routes.py           # Controller：頁面 + JSON API + SSE 串流代理
│   └── db.py               # Repository：SQLite（conversations / messages）
├── templates/
│   ├── login.html
│   └── index.html
├── static/
│   ├── app.js              # 對話清單、串流渲染、停止、Markdown
│   ├── style.css           # 深色主題、行動版
│   └── vendor/             # marked.min.js、purify.min.js（離線內附）
├── tests/                  # pytest（假造上游，不打真 API）
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .gitignore
├── .dockerignore
├── requirements.txt
└── README.md
```

---

## 2. 本機啟動

需求：Python 3.12（3.10+ 應可）、可連到 Hermes API server。

```bash
cd hermes-chat
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# 編輯 .env：至少填 API_SERVER_KEY、APP_PASSWORD、SECRET_KEY
set -a; source .env; set +a

python run.py
# → http://127.0.0.1:8000
```

`SECRET_KEY` 可以用下列指令產生：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

> 沒有 `.env` 時也可以直接用環境變數啟動；缺 `API_SERVER_KEY` 或 `APP_PASSWORD`
> 會**啟動失敗並印出原因**，不會用空 key 硬跑。

跑測試（不需要真 key、不會連 Hermes）：

```bash
pytest -q
```

---

## 3. Docker 啟動

```bash
cd hermes-chat
cp .env.example .env
# 編輯 .env：API_SERVER_KEY、APP_PASSWORD、SECRET_KEY
# HERMES_URL 在容器內要指向 host：
#   HERMES_URL=http://host.docker.internal:8642/v1
docker compose up -d --build
docker compose logs -f hermes-chat
```

- `extra_hosts: host.docker.internal:host-gateway` 讓容器連得到 host 上的 Hermes。
- SQLite 掛在 `./data:/app/data`（容器內 `DB_PATH=/app/data/hermes_chat.db`），重建容器資料不會掉。
- gunicorn 參數：`--workers 2 --threads 8 --timeout 900`（串流長回覆不會被 30 秒 default timeout 砍掉）。
- 健康檢查：`GET /healthz` → `{"status":"ok"}`。

---

## 4. 環境變數

| 變數 | 必填 | 預設 | 說明 |
|---|---|---|---|
| `HERMES_URL` | 是 | `http://127.0.0.1:8642/v1` | Hermes API base URL（要含 `/v1`）。Docker 內用 `http://host.docker.internal:8642/v1` |
| `API_SERVER_KEY` | **是** | 空 | Hermes Bearer key，只放伺服器端；空值會拒絕啟動 |
| `APP_PASSWORD` | **是** | 空 | 網站登入密碼（單一密碼） |
| `SECRET_KEY` | 建議 | 隨機臨時值 | Flask session 簽章；未設定會每次重啟失效並印警告 |
| `DB_PATH` | 否 | `./data/hermes_chat.db` | SQLite 檔案路徑 |
| `HERMES_MODEL` | 否 | `hermes-agent` | 模型名稱（Hermes 固定 `hermes-agent`） |
| `HERMES_TIMEOUT` | 否 | `600` | 上游讀取逾時（秒），長任務可能 1–3 分鐘 |
| `HERMES_CONNECT_TIMEOUT` | 否 | `10` | 連線逾時（秒） |
| `HERMES_SYSTEM_PROMPT` | 否 | 空 | 若有值，會插在 `messages` 最前面當 system prompt |
| `HERMES_SESSION_KEY` | 否 | 空 | 跨對話的穩定記憶識別（`X-Hermes-Session-Key`） |
| `APP_TITLE` | 否 | `Hermes 聊天` | 頁面標題 |
| `SESSION_HOURS` | 否 | `12` | 登入有效時數 |
| `SESSION_COOKIE_SECURE` | 否 | `false` | 走 HTTPS 時設 `true` |
| `PORT` | 否 | `8000` | `python run.py` 的監聽埠 |

`.env.example` 只有空值與說明；`.gitignore` 已排除 `.env`、`*.db`、`__pycache__`。

---

## 5. API 端點

| Method | 路徑 | 登入 | 說明 |
|---|---|---|---|
| `GET` | `/login` | – | 登入頁 |
| `POST` | `/login` | – | 表單登入（`password`、選填 `next`），成功 302 |
| `POST` | `/logout` | – | 登出並清 session |
| `GET` | `/` | 是 | 聊天介面；未登入 302 → `/login` |
| `GET` | `/healthz` | – | 健康檢查 |
| `GET` | `/api/conversations` | 是 | 對話清單（`updated_at` 新→舊，含 `message_count`） |
| `POST` | `/api/conversations` | 是 | 建立對話，body 可帶 `{"title": "..."}`（選填），回 201 |
| `GET` | `/api/conversations/<id>` | 是 | 對話 + 全部訊息 |
| `DELETE` | `/api/conversations/<id>` | 是 | 刪除對話（連同訊息 cascade） |
| `POST` | `/api/conversations/<id>/messages` | 是 | 送出訊息，回 `text/event-stream` |

`/api/*` 未登入一律回 **401 JSON**（不是 302），前端才能正確處理。

### 訊息串流 API 範例

```bash
# 登入拿 cookie
curl -c /tmp/hc.cookie -X POST http://127.0.0.1:8000/login \
     -d 'password=你的密碼' -o /dev/null -w '%{http_code}\n'

# 建對話
CID=$(curl -s -b /tmp/hc.cookie -X POST http://127.0.0.1:8000/api/conversations \
      -H 'Content-Type: application/json' -d '{}' | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')

# 串流送出
curl -N -b /tmp/hc.cookie -X POST \
     "http://127.0.0.1:8000/api/conversations/$CID/messages" \
     -H 'Content-Type: application/json' \
     -d '{"content":"用三句話介紹你自己"}'
```

回應格式（每行 `data: <JSON>`）：

```
data: {"type":"tool","label":"search_customers：王小明"}
data: {"type":"delta","text":"你"}
data: {"type":"delta","text":"好"}
data: {"type":"done","message_id":42}
```

---

## 6. 安全性注意事項

- **金鑰只在伺服器端**：`API_SERVER_KEY` 只從環境變數讀，只出現在 `Authorization` 標頭；
  不會寫入 HTML、JS、日誌、DB 或測試。
- **不要開 CORS 給瀏覽器直連 Hermes**：本站是同源代理，瀏覽器只跟 Flask 講話。
- **建議反向代理 + HTTPS**：nginx/Caddy 前面終止 TLS；nginx 要關 SSE 緩衝
  （本專案已回 `X-Accel-Buffering: no`，nginx 端仍建議 `proxy_buffering off;`）。
  走 HTTPS 時把 `SESSION_COOKIE_SECURE=true`。
- `SECRET_KEY` 請用固定隨機值；未設定時會用臨時金鑰（重啟即登出所有人）。
- Session cookie：`HttpOnly`、`SameSite=Lax`，12 小時後過期。
- 登入密碼用 `hmac.compare_digest` 固定時間比較；`next` 參數只接受站內相對路徑（防 open redirect）。
- 已加基本安全標頭：CSP（只允許同源資源）、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`。
- 建議再加一層網路限制（VPN / IP allowlist / basic auth），因為只有單一密碼。
- 模型輸出以 marked 轉 HTML 後再過 DOMPurify 清洗，降低 XSS 風險；仍不建議把本站公開上網。

---

## 7. 已知限制 / 刻意取捨

- **單一密碼、沒有多使用者**：沒有註冊、沒有帳號、沒有權限分級，也**沒有對話隔離**——
  知道密碼的人看到同一個對話池。要多人用請加使用者表 + 每筆對話綁 owner。
- **沒有 CSRF token**：靠 `SameSite=Lax` cookie + JSON API（跨站表單送不出 JSON）降低風險；
  要更嚴謹可加 double-submit token。
- **停止只停前端**：按「停止」會 abort 瀏覽器連線，Flask 端收到 `GeneratorExit` 會把已收到的
  部分回覆寫入 DB；但 Hermes 上游那一輪不一定會立刻中止（API 沒有 cancel 端點）。
- **沒有重試／佇列**：上游 401/500／逾時一律轉成 `error` 事件顯示，重新送出即可。
- **SQLite 單檔**：適合個人／小團隊；多 worker 寫入靠 WAL + busy_timeout，量再大要換 DB。
- **前端未用 Vue/Bootstrap**：本卡片交付範圍指定 `static/app.js` + `style.css`，因此用原生 JS
  實作（無 CDN 依賴、離線可用、載入快）；Markdown 用內附的 marked + DOMPurify。
- **Markdown 在串流中即時重繪**：為避免每一字都重排，前端節流約 60ms 更新一次。

---

## 8. 測試

`tests/` 用 pytest + monkeypatch 假造上游（`app.hermes.stream_chat`、`requests.post`），
**不連真 Hermes、不使用真 key**。覆蓋：

- 未登入：頁面 302、`/api/*` 401、錯密碼 401、open redirect 防護、登出清 session
- 對話 CRUD：建立／列表／詳情／刪除／404
- 串流：delta 累積、工具事件、`done` 落庫、第二輪送完整歷史、第一則訊息自動成為標題
- 上游錯誤：401/500/逾時/連線失敗 → `error` 事件；部分回覆仍落庫
- 邊界：空訊息 400、不存在的對話 404、`system prompt` 插入

```bash
pytest -q
# 37 passed
```

---

## 9. 放到網際網路上

本站是 Flask 應用，**不能放 GitHub Pages**（那是純靜態）。三個可行做法：

1. **同一台主機 + Caddy（最省事）**
   ```
   chat.example.com {
       reverse_proxy 127.0.0.1:8000
       flush_interval -1          # SSE 必要
   }
   ```
   `docker compose up -d` 起站、Caddy 自動申請憑證，`SESSION_COOKIE_SECURE=true`。
2. **另一台主機**
   把 `HERMES_URL` 指到跑 Hermes 那台的位址（例如 `http://192.168.8.171:8642/v1`），
   確認 API server 的 `API_SERVER_HOST` 有綁對外介面，並用防火牆限制來源 IP。
3. **雲端容器**（Fly.io / Railway / Render）
   需要能連回你家的 Hermes，通常得配 Tailscale 或 Cloudflare Tunnel，不要直接把 8642 曝露到公網。

> 8642 這個 API server 背後是**完整的 terminal 權限**，對外開放等於把主機交出去。
> 站台本身至少要有 HTTPS + 強密碼；要更安全再加一層 IP allowlist 或 VPN。
