# Virtual Prism — 系統架構文件

> 各流程拆成獨立的 Mermaid 檔，放在 [`flows/`](flows/)；合併成一張的大圖在 [architecture-flow.md](architecture-flow.md)。
> 文件裡出現的每一條 `METHOD /api/...` 都由 `backend/tests/test_docs_in_sync.py` 對照 FastAPI 實際註冊的路由，寫錯會讓 CI 失敗。

## 流程總覽

```mermaid
flowchart LR
    AUTH["🔐 用戶認證"]
    ONBOARD["🧬 Persona 建立"]
    DASH["📊 Dashboard"]
    GEN["⚙️ 貼文生成\nPipeline"]
    CHAT["💬 聊天發文"]
    REVIEW["🔍 審核 & 重繪"]
    SHARE["📅 排程 & 分享"]
    ADMIN["🛡️ Admin 管理"]

    AUTH --> ONBOARD --> DASH
    DASH --> GEN --> REVIEW --> SHARE
    DASH --> CHAT --> SHARE
    ADMIN -.->|"調整額度"| GEN
```

## 流程目錄

| # | 流程 | 說明 | 檔案 |
|---|------|------|------|
| 01 | 用戶認證 | 註冊、信箱驗證、登入、JWT cookie | [01-auth.mmd](flows/01-auth.mmd) |
| 02 | Persona 建立 | 人臉上傳、AI 分析、人設卡 | [02-onboarding.mmd](flows/02-onboarding.mmd) |
| 03 | Dashboard | 月曆、貼文面板、新增貼文入口 | [03-dashboard.mmd](flows/03-dashboard.mmd) |
| 04 | 內容類型選擇 | 5 種內容類型，以及聊天發文的獨立入口 | [04-content-types.mmd](flows/04-content-types.mmd) |
| 05 | 貼文生成 Pipeline | Claude → Replicate → Cloudinary → 排程 JSON | [05-post-generation.mmd](flows/05-post-generation.mmd) |
| 06 | 聊天發文 | 話題 → AI 提問 → 逐題回答 → 合成長文 → 編輯 → 排程 | [06-chat-to-post.mmd](flows/06-chat-to-post.mmd) |
| 07 | 審核與重繪 | 改文案、一鍵重繪、套用新圖 | [07-review-regenerate.mmd](flows/07-review-regenerate.mmd) |
| 08 | 排程與分享 | 貼文狀態、Web Share 分享、取消排程 | [08-scheduling-sharing.mmd](flows/08-scheduling-sharing.mmd) |
| 09 | Admin 管理 | 額度調整、強制驗證、備份 | [09-admin.mmd](flows/09-admin.mmd) |

## 技術棧

| 層次 | 技術 |
|------|------|
| Frontend | Next.js 16（App Router）、React 18、TypeScript、Tailwind CSS |
| Backend | Python 3.11、FastAPI；登入 token 用 PyJWT（HS256） |
| AI / LLM | Claude Haiku（外觀分析、人設、內容規劃、聊天發文提問）、Claude Sonnet（聊天發文合成長文） |
| Image Gen | Replicate — `flux-kontext-max`（有參考臉照）／`flux-dev-realism`（無參考臉照） |
| Storage | JSON 檔案（使用者、Persona、排程、聊天 session），沒有資料庫 |
| Infra | Cloudinary CDN、Resend Email、Redis（rate limit，選用）、S3 相容儲存（備份，選用） |

## 貼文狀態

貼文存在 `backend/data/` 的排程 JSON，欄位定義以 `backend/app/services/schedule_storage.py` 的 docstring 為準。

**所有 JSON 檔**（使用者、Persona、排程、聊天 session）都經由 `app/services/atomic_file.py` 原子寫入：先寫暫存檔、fsync，再 `os.replace`。程序在任何時間點被停掉（例如重新部署），檔案不是舊的完整內容就是新的完整內容。暫存檔名是 `.{原檔名}.XXXX.tmp`，不會被各處的 `glob("*.json")` 掃到。不要再用 `open(path, "w")` 直接覆寫，`tests/test_atomic_writes.py` 會擋。

檔案鎖實作在 `app/services/file_lock.py`（`fcntl.flock`，可重入，持有期間不可 `await`），排程與使用者額度共用；鎖檔一律點開頭（`.{id}.lock`），不會被 `glob("*.json")` 掃到，備份也會排除。

**聊天合成的重試**（#636）— 合成在背景跑（`asyncio.create_task`），session 記下這次開始的時間 `synthesis_started_at`，也當作這次合成的識別。狀態是 `error`，或 `synthesizing` 但超過 `SYNTHESIS_STALE_SECONDS = 180` 秒（背景任務被部署中斷就會停在這裡）時可以重新觸發；還在跑的回 409，不重複花錢。Claude 呼叫逾時 120 秒，比卡住的判定短。背景任務寫回結果前會重讀 session，開始時間不是自己的（已經有人重試）就丟掉結果。改答案時，`done`／`error` 的 session 退回 `questioning`，草稿頁載入時才重新合成；草稿頁載入時先看狀態，草稿已好就直接顯示、合成中就等，重新整理不會再合成一次；輪詢 200 秒仍沒結果就顯示錯誤與重試按鈕。

排程檔另外的規則（#628）：
- 每份排程有一個鎖檔 `.{persona_id}.lock`，用 `fcntl.flock` 互斥，跨執行緒、跨程序都有效，所以之後開多個 worker 也不會互相覆蓋。
- 要改既有排程一律用 `editing_schedule()` 或 `append_posts()`，讀、改、寫都在鎖內完成；不要自己 `load_schedule` 再 `save_schedule`。鎖是同步的，區塊內不可 `await`。
- 讀不懂的排程檔不會當成空排程：`load_schedule` 丟 `ScheduleCorruptError`，API 回 500，檔案原封不動留著人工救回。

| status | 何時出現 | 月曆顏色 |
|--------|---------|---------|
| `draft` | 一般貼文生成後；取消排程後 | 灰 |
| `scheduled` | 設定排程時間後（聊天發文的 publish 頁，或 Dashboard 貼文面板） | 紫 |
| `shared` | 使用者在 Dashboard 分享成功後 | 藍 |
| `regenerating` | 只存在於前端，重繪進行中的暫時狀態 | 黃 |

## 節點顏色

| 顏色 | 意義 |
|------|------|
| 🟣 紫 | 使用者看得到的畫面／React 元件 |
| 🔵 藍 | 後端 API 端點與內部服務 |
| 🟠 橘 | 外部第三方服務 |
| 🟢 綠 | 持久化儲存（JSON 檔案／CDN） |

## 關鍵設計決策

**不自動發布** — 系統不串接任何社群平台。`scheduled_at` 是日曆上的計畫時間，到點不會觸發任何動作，介面上也明講這一點。排程時間以使用者當地時區送出（例如 `+08:00`），貼文落在月曆的哪一天以該時區的日期為準。設定與取消排程都走 `PATCH /api/life-stream/schedule/:persona_id/:post_id/scheduled-at`（給 `null` 即取消）。貼文由使用者在 Dashboard 透過 Web Share API 分享；瀏覽器不支援時改為下載圖片。Instagram 發布與留言自動回覆已於 2026-03-15 移除（commit `f7789a0`）。

**雙模式生圖** — Persona 有 `reference_face_url`（Onboarding 上傳）時用 `flux-kontext-max` 維持臉部一致；沒有時用 `flux-dev-realism`。

**V7 LDR realism prompt** — 所有生圖 prompt 都加上低動態範圍、「未修圖的手機照片」後綴，降低被判定為 AI 生成的機率。

**額度** — 每個帳號最多生成 `POST_QUOTA = 3` 篇圖文。單篇新增扣 1 篇；批次生成（`generate-schedule`）依實際產出篇數扣，一批固定最多 `SCHEDULE_DAYS = 3` 篇（模型多回的天數會被捨棄），剩餘額度不足一整批時回 403、不生成也不扣。額度在**生成前預扣**（#635）：在使用者檔的鎖內讀最新已用量、檢查、預扣（`users_storage.reserve_posts`），所以同時送出多個請求也只會有剩餘額度那麼多個通過；生成失敗全額退回、批次少產出退差額（`refund_posts`）。預扣發生在上傳參考圖與呼叫 Claude／Replicate 之前，日期格式、每日 3 篇等檢查失敗時不扣。程序在生成途中被停掉（例如部署）時預扣不會退回，寧可少給一篇也不讓額度被繞過，需要時用 admin 端點補。新產出的貼文接在原本的排程後面，不會覆蓋既有貼文。Admin 可用 `POST /api/admin/quota/adjust` 加額度或歸零。聊天發文不佔這個額度。

**聊天 session 不保留** — 聊天發文的問答只是產生長文的過程。`POST /api/chat-sessions/:session_id/publish` 寫完貼文就刪除 session；使用者中途離開的 session 由背景排程每 6 小時清一次，存活上限 24 小時（`CHAT_SESSION_TTL_HOURS`、`CHAT_SESSION_CLEANUP_INTERVAL_HOURS`）。

**備份** — 背景工作預設每 6 小時把 `data/` 打包成 tar.gz，存在 `data/backups/`，本機保留最新 7 份；有設 `BACKUP_S3_BUCKET` 時同時上傳到 S3 相容儲存。也可用 `POST /api/admin/backup` 手動觸發。
- 正式環境的 Railway Volume 掛在 `/app/data`，所以備份放在 `data/backups/` 才不會隨部署消失（#632）。打包時排除 `data/backups/` 本身、暫存檔與鎖檔。
- 備份先寫成 `.backup_*.tmp` 再改名，寫到一半被停掉不會留下看似正常的壞備份。
- 啟動時看最新備份的時間：超過間隔或還沒有備份，就在啟動後 1 分鐘補跑；否則等到下次該跑的時間。部署再頻繁也備份得到，也不會每次部署都多一份、把較舊的備份擠掉。
- `/health` 的 `backup` 依磁碟上的備份回報（`last_backup_at`、`local_backups`），重啟後仍正確。
- 還原：把備份解開，用裡面的 `data/` 覆蓋 Volume 上的 `/app/data`（保留 `data/backups/`），再重新部署。
- ⚠️ 沒設 S3 時，備份與資料在同一顆 Volume，Volume 壞掉或被刪會一起消失。

**API 存取控制** — 分四層，定義在 `backend/app/api/deps.py`，每條路由屬於哪一層由 `backend/tests/test_authorization.py` 的 `ROUTE_POLICY` 表逐條列管，新路由沒宣告會讓 CI 失敗。

| 層級 | 檢查 | 適用 |
|------|------|------|
| 前端識別 | `X-Api-Key` 中介層 | 所有 `/api/*`（註冊、登入等少數公開路徑例外） |
| 登入 | JWT HttpOnly cookie | 所有資料端點 |
| 擁有者 | `persona_id` 必須等於登入者的 uuid，否則 403 | 排程、Persona、圖文生成、聊天發文 |
| Admin | `X-Admin-Key`，對應 `ADMIN_API_KEY` | `/api/admin/*` |

**登出與憑證撤銷**（#640）— 憑證效期 14 天，每張都有隨機的 `jti`。登出時把這張的 `jti` 記進 `data/revoked_tokens.json`（Volume 上，部署與重啟後仍有效，備份也會包含），到期時間等於憑證的 `exp`，寫入時清掉過期項目；之後這張憑證在所有需要登入的端點都是 401。只撤銷那一台裝置，其他裝置的憑證不受影響。沒有 `jti` 的憑證（#640 之前發的）無法撤銷，一律視為無效。撤銷清單讀不到時回 503、不當作空清單，檔案保留不覆蓋。

**忘記密碼**（#641）— `POST /api/auth/forgot-password` 不管帳號存不存在都回同一句話。帳號存在時產生 32 bytes 的隨機重設碼，使用者檔只存 SHA-256（`reset_token_hash`）與到期時間（1 小時），原文只出現在寄出的信裡；再申請一次會讓舊連結失效。`POST /api/auth/reset-password` 在使用者檔的鎖內核對，重設碼一次性；成功後 Email 視為已驗證，並把 `session_epoch` +1：憑證帶 `ep`，與使用者檔不一致就 401，所以**這個帳號所有既有的登入（包括被偷走的）都會失效**。重設後不自動登入。本機（`FRONTEND_URL` 含 localhost）回應會多一個 `dev_reset_url`，與註冊相同。

**刪除帳號**（#642）— 設定頁 → `POST /api/auth/delete-account`，要登入且再輸入一次密碼（被偷走的 cookie 不能直接刪帳號），依使用者限流防猜密碼。刪除帳號、Persona、排程、聊天 session（`user_id` 或 `persona_id` 是這個 uuid），以及這些 JSON 裡出現的、屬於我們 cloud 的 Cloudinary 圖片（`app/services/account_deletion.py`）。帳號檔最後才刪，中途失敗時可以用同一組帳密重試；圖片在本機資料刪完後盡力刪除，失敗只記 log、不擋刪除。刪除後舊憑證都 401，同一個 Email 可以重新註冊（新的 uuid）。備份不改寫：刪除的資料最遲在備份輪替後消失（每 6 小時一份、保留 7 份，約 42 小時）。沒存進任何 JSON 的上傳圖（例如 onboarding 分析到一半就離開）無法追蹤，不會被刪。

**修改密碼**（#646）— 設定頁 → `POST /api/auth/change-password`，要登入且輸入目前的密碼，依使用者限流防猜密碼。新密碼規則與註冊相同、不能與目前相同；這些便宜的檢查在 bcrypt 之前做。寫入時在使用者檔的鎖內確認密碼 hash 沒被同時改過（否則 409），成功後 `session_epoch` +1 讓其他裝置全部登出，這個請求換一張新 cookie 讓本裝置維持登入，並清掉登入失敗鎖。

`X-Api-Key` 會打包進前端 bundle，等於公開，它只用來擋掉不是我們前端發出的請求，**不是任何人的身分證明**。`ADMIN_API_KEY` 不出現在前端；未設定、或與 `API_SECRET_KEY` 相同時，admin 端點一律回 503。

**上傳圖片**（#644）— 所有上傳點（外觀分析、建立 Persona、單篇生成、重繪、聊天參考圖）共用 `app/api/uploads.py`：只收 `image/*`、每張最多 10 MB、空檔拒絕，最多只讀上限 +1 bytes 進記憶體；超過回 413、類型或空檔回 422，都在預扣額度、上傳 Cloudinary、呼叫 Claude 之前擋下。multipart 解析會先把整包收進暫存檔，所以 `main.py` 另外依 `Content-Length` 擋掉超過 31 MB（3 張 × 10 MB 加表單欄位）的請求；這個 413 仍帶 CORS header，前端讀得到原因。

**一個帳號一個 Persona** — `persona_id` 就是使用者的 uuid。建立 Persona 時後端一律帶入登入者的 uuid，不接受其他值。

**開發工具** — `POST /api/image/generate`、`POST /api/image/retest`、`POST /api/poc/model-comparison` 會花生圖費用又沒有額度限制，需要登入，且 `ENV=production` 時回 404。前端不放開發用的頁面（#645 移除了 `/debug`、`/poc/model-comparison`），`frontend/app/no-dev-pages.test.ts` 守門；開發工具端點用 HTTP 直接呼叫。

**頻率限制** — 分兩種，超過都回 429 並帶 `Retry-After`。登入後會花錢（Claude、Replicate、Cloudinary）的端點依使用者計數，在登入與擁有者檢查之後才算，未登入的請求不占任何人的額度。上限全部登記在 `backend/app/api/cost_limits.py`，由 `backend/app/api/deps.py` 的 `cost_limit` 套用；一個動作可以同時有每分鐘與每天的上限，先檢查短的，被擋下的請求不占長的次數。429 的 `detail` 寫明動作、上限與還要等多久，`Retry-After` 是實際要等的秒數（#634）：

| 端點 | 每分鐘 | 每天 |
|---|---|---|
| `POST /api/genesis/analyze-appearance` | 5 | — |
| `POST /api/life-stream/generate-schedule/:persona_id` | 2 | — |
| `POST /api/life-stream/regenerate/:content_id` | 3 | 30 |
| `POST /api/genesis/create-persona` | 3 | 10 |
| `POST /api/genesis/confirm-persona` | 3 | 10 |
| `POST /api/chat-sessions` | 5 | 30 |
| `POST /api/chat-sessions/:session_id/synthesize` | 3 | 30 |
| `POST /api/chat-sessions/:session_id/image` | 10 | 60 |
| `POST /api/auth/delete-account`（不花錢，防猜密碼） | 5 | 10 |
| `POST /api/auth/change-password`（不花錢，防猜密碼） | 5 | 10 |

計數存在記憶體（沒設 `REDIS_URL`），每次部署歸零。新增會花錢的端點時要登記進上限表，`backend/tests/test_cost_limits.py` 會檢查。

還沒登入的端點只能依 IP 計數：`POST /api/auth/register` 每小時 5 次、`POST /api/auth/login` 每 15 分鐘 10 次；會寄信的 `POST /api/auth/forgot-password`、`POST /api/auth/resend-verification` 每小時 5 次，`POST /api/auth/reset-password` 每 15 分鐘 10 次。會寄信的兩個端點另外依收件信箱計數，每個信箱每小時最多 3 封（不管帳號存不存在都一樣計數，不會洩漏誰有註冊），防止拿別人的信箱灌信（#641）。登入另外依 Email 計數（#643）：IP 限流擋不住換很多 IP 猜同一個帳號，所以同一個 Email 15 分鐘內失敗 10 次就暫時鎖住，回 429 和 `Retry-After`，鎖住期間連正確密碼也擋、不比對密碼。每次嘗試先記一筆、密碼正確就清掉，留下的都是失敗，同時湧入的請求也不會一起溜過；鎖住期間的嘗試不記錄，最舊一筆滑出時間窗就能再試。不存在的 Email 一樣計數、一樣鎖，也比對一次同樣 cost 的假 bcrypt hash，回應內容與時間都不洩漏帳號是否存在。知道 Email 就能惡意鎖住別人 15 分鐘，所以重設密碼成功會解鎖：本人用忘記密碼就能立刻登入。計數在記憶體（沒設 `REDIS_URL` 時），服務重啟會歸零。「每個帳號只猜一兩次、猜很多帳號」的密碼噴灑不在這層處理。「同一個客戶端」以 IP 判定，而請求裡的 header 是客戶端自己可以填的，所以只信任環境變數 `CLIENT_IP_HEADER` 指定、由前面那台代理設定的 header；沒設定時在 Railway 上用 `X-Real-IP`，其他環境只看連線來源位址。`X-Forwarded-For` 不會被讀取，`start.sh` 也用 `--no-proxy-headers` 讓 uvicorn 不去解讀它。服務在代理後面卻沒設對時，所有使用者會共用同一個額度，後端會記一行 warning。

**依賴版本** — 後端依賴釘在 `backend/requirements.txt`，升級前後用 OSV 查漏洞（#633 升級後含間接依賴 0 個已知漏洞）。`anthropic==0.18.0` 與 httpx 0.28 以上不相容（建立 client 時會因 `proxies` 參數失敗），所以 httpx 釘在 0.26；要升 httpx 得先升 anthropic SDK。FastAPI 0.16x 起 `app.routes` 不再攤平子路由，測試要列舉路由請用 `backend/tests/_routes.py`。前端依賴用 `npm audit` 檢查（#637 升級到 Next 16.5.2、postcss 8.5.35 後 0 項）。Next 16 需要 Node 20.9 以上；React 仍是 18。`requirements.txt` 只放程式真的 import 的套件（#638），`tests/test_requirements_in_use.py` 雙向檢查；沒被 import 但執行時需要的（`uvicorn`、`python-multipart`）要寫進測試的例外清單並附原因。基底映像 `python:3.11-slim` 自帶的 pip／setuptools 在 Dockerfile 先升級並釘版本（#639），OSV 檢查範圍是映像內全部套件（含基底自帶），目前 0 項。

## 已知的缺口

寫文件時對照程式發現、尚未處理的事項：

- `POST /api/life-stream/generate-schedule/:persona_id`（3 天批次）、`POST /api/image/generate`、`POST /api/image/retest` 沒有前端呼叫端。
- 排程時間到了不會有任何提醒（沒有 email 或推播），使用者得自己記得回來分享。
- `/schedule` 頁沒有任何導覽入口。
- 沒有 Admin 後台畫面，三個 admin 端點都靠人工發 HTTP 請求。
- 一鍵重繪（`POST /api/life-stream/regenerate/:content_id`）不計入額度，只受頻率限制（每人每天 30 次）。
