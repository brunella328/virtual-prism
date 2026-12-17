# Virtual Prism — Architecture Flow

Virtual Prism 是 B2B 的 AI 虛擬網紅內容生產平台：代理商在幾分鐘內建立 Persona，由 AI 產出圖文，排進內容日曆，再由使用者自行分享到社群。

下圖把 [`flows/`](flows/) 的 9 張分流程圖合併成一張：認證、Onboarding、Dashboard、內容類型、圖文生成 Pipeline、聊天發文、審核與重繪、排程與分享、Admin。

**系統不會自動發布到任何社群平台**；Instagram 發布與留言自動回覆已於 2026-03-15 移除（commit `f7789a0`）。

---

```mermaid
flowchart TD

    %% ─────────────────────────────────────────────
    %% Node classes
    %% ─────────────────────────────────────────────
    classDef screen   fill:#7c3aed,color:#fff,stroke:#5b21b6,rx:8
    classDef api      fill:#1d4ed8,color:#fff,stroke:#1e3a8a,rx:4
    classDef ext      fill:#d97706,color:#fff,stroke:#92400e,rx:4
    classDef store    fill:#15803d,color:#fff,stroke:#14532d,rx:4

    %% ─────────────────────────────────────────────
    %% 0. AUTH FLOW
    %% ─────────────────────────────────────────────
    subgraph AUTH["🔐 User Authentication"]
        direction TB
        A1([Register Page]):::screen
        A2([Login Page]):::screen
        A3([Verify Email Page]):::screen
        A4[POST /api/auth/register]:::api
        A5["POST /api/auth/login\n同一個 Email 15 分鐘失敗 10 次 → 暫時鎖住"]:::api
        A6[GET  /api/auth/verify-email]:::api
        A7[(Users JSON Store)]:::store
        A8{{Resend — Email Service}}:::ext
        A9["JWT Cookie — 14 days\n登出時撤銷這張（revoked_tokens.json）"]:::store
        R1([Forgot Password Page]):::screen
        R2["POST /api/auth/forgot-password\n不洩漏帳號是否存在；每信箱每小時 3 封"]:::api
        R3([Reset Password Page]):::screen
        R4["POST /api/auth/reset-password\n重設碼一次性、1 小時；session_epoch +1"]:::api
        P1([Settings — 修改密碼]):::screen
        P2["POST /api/auth/change-password\n目前密碼；session_epoch +1、本裝置換新 cookie"]:::api
        D1([Settings — 刪除帳號]):::screen
        D2["POST /api/auth/delete-account\n再輸入密碼；聊天 → 排程 → Persona → 帳號"]:::api
        D3{{Cloudinary — destroy}}:::ext

        A1 -->|email + password| A4
        A4 -->|bcrypt hash + uuid| A7
        A4 -->|verification link| A8
        A8 -->|email to user| A3
        A3 -->|?token=xxx| A6
        A6 -->|mark verified| A7
        A6 --> A9
        A2 -->|email + password| A5
        A5 -->|check hash| A7
        A5 --> A9
        A2 -->|忘記密碼？| R1
        R1 -->|email| R2
        R2 -->|存重設碼雜湊| A7
        R2 -->|reset link| A8
        A8 -->|email to user| R3
        R3 -->|token + 新密碼| R4
        R4 -->|換密碼、既有登入全部失效| A7
        R4 -->|導回| A2
        P1 -->|current + new| P2
        P2 -->|新 hash、epoch +1| A7
        D1 -->|password| D2
        D2 -->|刪除名下所有資料| A7
        D2 -->|盡力刪除圖片| D3
        D2 -->|/login?deleted=1| A2
    end

    %% ─────────────────────────────────────────────
    %% 1. ONBOARDING — PERSONA CREATION
    %% ─────────────────────────────────────────────
    subgraph ONBOARD["🧬 Onboarding — Persona Setup"]
        direction TB
        B1([Onboarding Page]):::screen
        B2[POST /api/genesis/analyze-appearance]:::api
        B3[POST /api/genesis/create-persona]:::api
        B4[PATCH /api/genesis/persona/:id]:::api
        B5{{Claude Vision — Haiku}}:::ext
        B6{{Cloudinary CDN}}:::ext
        B7[(Personas JSON Store)]:::store
        B8([PersonaCard Component]):::screen

        B1 -->|"① upload 1–3 face photos"| B2
        B2 -->|base64 images| B5
        B5 -->|"appearance JSON\n(facial_features, image_prompt…)"| B2
        B1 -->|"② one-sentence description\n+ content_types"| B3
        B3 -->|description| B5
        B5 -->|"persona JSON\n(name, occupation, personality…)"| B3
        B1 -->|face photo| B6
        B6 -->|reference_face_url| B3
        B3 -->|auto-confirm + save| B7
        B3 -->|auto-generate example post| B5
        B4 -->|partial update| B7
        B7 --> B8
    end

    %% ─────────────────────────────────────────────
    %% 2. DASHBOARD
    %% ─────────────────────────────────────────────
    subgraph DASH["📊 Dashboard"]
        direction LR
        C1([Dashboard Page]):::screen
        C2([MonthCalendar Component]):::screen
        C3([Post Detail Panel]):::screen

        C1 --> C2
        C1 --> C3
    end

    %% ─────────────────────────────────────────────
    %% 3. CONTENT TYPE SELECTION
    %% ─────────────────────────────────────────────
    subgraph CTYPES["🎨 Content Type Selection"]
        direction LR
        D1{Select Content Type}
        D2["📚 Educational\n(知識分享)"]
        D3["🎉 Entertainment\n(娛樂互動)"]
        D4["📢 Promotional\n(產品推廣)"]
        D5["💬 Engagement\n(社群互動)"]
        D6["📖 Personal Story\n(個人故事)"]
        D7(["💬 聊天發文\n獨立入口，不是 content_type"]):::screen

        D1 --> D2 & D3 & D4 & D5 & D6
    end

    %% ─────────────────────────────────────────────
    %% 4A. STANDARD POST GENERATION PIPELINE
    %% ─────────────────────────────────────────────
    subgraph PIPELINE["⚙️ Post Generation Pipeline"]
        direction TB
        E1[AddPostModal — date + type + hint]:::screen
        E2[POST /api/life-stream/generate-post/:persona_id]:::api
        E3["POST /api/life-stream/generate-schedule/:persona_id\n3 天批次 — 目前沒有前端入口"]:::api
        E4{{Claude Haiku — Content Planner}}:::ext
        E5[comfyui_service.build_realism_prompt]:::api
        E6{Has face reference URL?}
        E7{{Replicate — flux-kontext-max\nMode A: face consistency}}:::ext
        E8{{Replicate — flux-dev-realism\nMode B: no face ref}}:::ext
        E9{{Cloudinary CDN}}:::ext
        E10[(Schedule JSON Store)]:::store
        E11[Quota check — POST_QUOTA = 3]:::api
        E12[increment_posts_generated]:::api

        E1 -->|single post| E2
        E2 & E3 --> E11
        E11 -->|ok| E4
        E4 -->|"scene_prompt + caption\n+ hashtags JSON"| E5
        E5 -->|"V7 LDR realism prompt\n(character + scene + camera)"| E6
        E6 -->|yes → Mode A| E7
        E6 -->|no  → Mode B| E8
        E7 & E8 -->|Replicate image URL| E9
        E9 -->|CDN URL| E10
        E10 -->|"draft post\n(status: draft)"| E12
    end

    %% ─────────────────────────────────────────────
    %% 4B. 聊天發文
    %% ─────────────────────────────────────────────
    subgraph CHATPOST["💬 聊天發文"]
        direction TB
        F1(["/chat-post/new — 輸入話題"]):::screen
        F2[POST /api/chat-sessions]:::api
        F3{{"Claude Haiku\n生成 5–10 個引導問題"}}:::ext
        F4(["questions 頁 — 逐題回答"]):::screen
        F5[POST /api/chat-sessions/:session_id/answer]:::api
        F6["POST /api/chat-sessions/:session_id/synthesize\n202，背景執行"]:::api
        F7{{"Claude Sonnet\n問答 → 長文"}}:::ext
        F8["GET /api/chat-sessions/:session_id/draft\n輪詢"]:::api
        F9(["synthesize 頁 — 編輯草稿"]):::screen
        F10[PATCH /api/chat-sessions/:session_id/draft]:::api
        F11(["publish 頁 — 選填參考圖 + 排程時間"]):::screen
        F12[POST /api/chat-sessions/:session_id/image]:::api
        F13[POST /api/chat-sessions/:session_id/publish]:::api
        F14[("Chat Session JSON\npublish 後刪除；逾 24 小時自動清除")]:::store

        F1 --> F2
        F2 --> F3
        F2 --> F14
        F2 --> F4
        F4 --> F5
        F5 --> F14
        F4 -->|答完| F6
        F6 --> F7
        F7 -->|draft_text| F14
        F14 --> F8
        F8 -->|done| F9
        F9 --> F10
        F10 --> F11
        F11 -.->|選填| F12
        F11 --> F13
        F13 -->|刪除 session| F14
    end

    %% ─────────────────────────────────────────────
    %% 5. REVIEW & REGENERATE
    %% ─────────────────────────────────────────────
    subgraph REVIEW["🔍 Review & Regenerate"]
        direction TB
        G1([Post Detail Panel]):::screen
        G3[PATCH /api/life-stream/schedule/:persona_id/:post_id/content]:::api
        G4[POST /api/life-stream/regenerate/:content_id]:::api
        G8[PATCH /api/life-stream/schedule/:persona_id/:post_id/image]:::api

        G1 -->|"edit caption + scene_prompt"| G3
        G1 -->|"one-click redraw"| G4
        G1 -->|套用重繪結果| G8
    end

    %% ─────────────────────────────────────────────
    %% 6. SCHEDULING & SHARING（系統不自動發布）
    %% ─────────────────────────────────────────────
    subgraph SCHED["📅 Scheduling & Sharing"]
        direction TB
        H1[GET /api/life-stream/schedule/:persona_id]:::api
        H2(["Post Detail Panel — 分享"]):::screen
        H3{navigator.canShare?}
        H4["Web Share API\n交給裝置的分享選單"]:::ext
        H5["下載圖片\n使用者手動上傳"]:::screen
        H6[PATCH /api/life-stream/schedule/:persona_id/:post_id/status]:::api
        H7(["/schedule 頁 — 取消排程"]):::screen
        H8(["Post Detail Panel — 排程"]):::screen
        H9[PATCH /api/life-stream/schedule/:persona_id/:post_id/scheduled-at]:::api

        H2 --> H3
        H3 -->|支援| H4
        H3 -->|不支援| H5
        H4 -->|"status: shared"| H6
        H8 -->|"設定／修改／取消"| H9
        H7 -->|"scheduled_at: null"| H9
    end

    %% ─────────────────────────────────────────────
    %% 7. ADMIN
    %% ─────────────────────────────────────────────
    subgraph ADMIN["🛡️ Admin — Quota Management"]
        direction LR
        K1[POST /api/admin/quota/adjust]:::api
        K2[POST /api/admin/force-verify]:::api
        K3[POST /api/admin/backup]:::api
        K4[(Users JSON Store)]:::store
        K5["backup_service\n預設每 6 小時"]:::api
        K6[("Backup .tar.gz\n本機 + 選用 S3")]:::store

        K1 -->|"add or reset posts_generated"| K4
        K2 -->|"force email_verified = true"| K4
        K3 --> K5
        K5 --> K6
    end

    %% ─────────────────────────────────────────────
    %% TOP-LEVEL CONNECTIONS
    %% ─────────────────────────────────────────────
    AUTH        --> ONBOARD
    ONBOARD     --> DASH
    DASH        --> CTYPES
    CTYPES      --> PIPELINE
    D7          --> F1
    PIPELINE    --> REVIEW
    C3          --> G1
    C3          --> H2
    ADMIN       -.->|"調整額度"| PIPELINE

    %% 跨區塊的邊（放在 subgraph 外，節點才會留在自己的區塊）
    C2 -->|"click date / +"| E1
    E12 --> A7
    F12 --> E9
    F13 -->|"status: scheduled"| E10
    G3 --> E10
    G4 --> E5
    G8 --> E10
    E10 --> H1
    H1 --> C2
    H6 --> E10
    H9 --> E10
```

---

## Node Colour Key

| Colour | Meaning |
|--------|---------|
| 🟣 Purple | User-facing screens / React components |
| 🔵 Blue | Backend API endpoints & internal services |
| 🟠 Amber | External third-party services |
| 🟢 Green | Persistent storage (JSON files / CDN) |

---

## Key Design Decisions

設計決策與已知缺口統一寫在 [ARCHITECTURE.md](ARCHITECTURE.md#關鍵設計決策)，不在這裡重複。
