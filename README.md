# Virtual Prism 🌈

> **B2B AI 虛擬網紅內容生產平台 MVP**

讓代理商在幾分鐘內建立一個有固定長相與人設的 AI 網紅，由系統產出圖文內容，排進內容日曆。

## 產品定位

- **目標客群**：B2B（品牌主／行銷代理商）
- **核心價值**：人設驅動 → AI 生成圖文 → 排進內容日曆 → 使用者自行分享到社群

> **系統不會自動發布到任何社群平台。** Instagram 發布與留言自動回覆已於 2026-03-15 整個移除（commit `f7789a0`）。
> 貼文完成後由使用者在 Dashboard 以裝置的分享功能送出，不支援分享的瀏覽器則下載圖片。

## 用戶旅程

1. **註冊**：Email 註冊並完成信箱驗證
2. **Onboarding**：上傳 1–3 張參考臉照 + 一句話描述，AI 反推外觀並生成人設卡
3. **生成**：在 Dashboard 月曆點日期，選內容類型生成單篇圖文（每帳號上限 3 篇）
4. **聊天發文**：輸入話題，回答 AI 提出的 5–10 個問題，由 AI 整理成長文，可編輯、可附參考圖
5. **審核**：修改文案、換圖、一鍵重繪
6. **排程與分享**：任何貼文都能設定排程時間排進日曆（只是提醒，不會自動發布）；發布由使用者自行分享

## 功能現況

| 功能 | 狀態 | 流程圖 |
|------|------|--------|
| 帳號（註冊、信箱驗證、登入、忘記密碼、修改密碼、刪除帳號） | ✅ 已完成 | [01](docs/flows/01-auth.mmd) |
| Persona 建立與編輯 | ✅ 已完成 | [02](docs/flows/02-onboarding.mmd) |
| Dashboard 月曆 | ✅ 已完成 | [03](docs/flows/03-dashboard.mmd) |
| 5 種內容類型 | ✅ 已完成 | [04](docs/flows/04-content-types.mmd) |
| 圖文生成 Pipeline | ✅ 已完成 | [05](docs/flows/05-post-generation.mmd) |
| 聊天發文 | ✅ 已完成（[Epic #4](https://github.com/brunella328/virtual-prism/issues/4) 待驗收） | [06](docs/flows/06-chat-to-post.mmd) |
| 審核與重繪 | ✅ 已完成 | [07](docs/flows/07-review-regenerate.mmd) |
| 排程與分享 | ✅ 已完成（不含自動發布） | [08](docs/flows/08-scheduling-sharing.mmd) |
| Admin（額度、強制驗證、備份） | ✅ 已完成 | [09](docs/flows/09-admin.mmd) |
| Instagram 發布、留言自動回覆 | ❌ 已移除 | — |

## 技術棧

| 層次 | 技術 |
|------|------|
| 前端 | Next.js 16（App Router）、React 18、TypeScript、Tailwind CSS |
| 後端 | Python FastAPI |
| 資料儲存 | JSON 檔案（`backend/data/`，不進版控），沒有資料庫 |
| LLM | Claude（Haiku：外觀分析、人設、內容規劃、聊天發文提問；Sonnet：聊天發文合成長文） |
| 生圖 | Replicate — `flux-kontext-max`（有參考臉照）／`flux-dev-realism`（無參考臉照） |
| 圖片 CDN | Cloudinary |
| Email | Resend |
| Rate limit | Redis（未設定時退回 in-memory） |
| 備份 | tar.gz 存在 Volume 上的 `data/backups/`，可選擇上傳 S3 相容儲存 |
| 測試 | 後端 pytest、前端 vitest |
| CI | GitHub Actions：`ci.yml`（lint、測試、型別檢查、建置）、`security.yml`（套件漏洞掃描，每次 push 與每週一） |

2026-02 的原始選型記錄與後來被推翻的部分見 [docs/tech-stack-decisions.md](docs/tech-stack-decisions.md)。

## 專案結構

```
virtual-prism/
├── frontend/              # Next.js 前端
│   ├── app/               # App Router 頁面
│   ├── components/        # 共用元件
│   ├── contexts/          # React context
│   └── lib/               # API 呼叫、工具函式
├── backend/               # Python FastAPI 後端
│   ├── app/
│   │   ├── api/           # 路由端點
│   │   ├── services/      # 業務邏輯
│   │   └── models/        # 資料模型
│   ├── scripts/           # 人工執行的探測腳本（會花錢，不是測試）
│   ├── tests/             # pytest
│   ├── requirements.txt
│   └── Dockerfile
└── docs/                  # 架構文件與流程圖
```

## 本地啟動

### 前提條件
- Node.js 20
- Python 3.11
- Anthropic、Replicate、Cloudinary 的 API key

不需要安裝資料庫。

### 後端
```bash
cd backend
cp .env.example .env
pip install -r requirements.txt
uvicorn app.main:app --reload
```

`.env` 至少要填 `JWT_SECRET_KEY`、`ANTHROPIC_API_KEY`、`REPLICATE_API_TOKEN` 與三個 `CLOUDINARY_*`。
要用 `/api/admin/*` 就另外設 `ADMIN_API_KEY`（沒設時 admin 端點回 503）；它不能與 `API_SECRET_KEY` 相同，也不要放進前端。

後端若放在反向代理後面，要用 `CLIENT_IP_HEADER` 指定代理設定的客戶端 IP header（Railway 會自動用 `X-Real-IP`），否則所有使用者共用同一個限流額度。說明見 `backend/.env.example`。
`JWT_SECRET_KEY` 沒設定時本機會用不安全的預設值，`ENV=production` 時則拒絕啟動。
每個變數的用途與預設值都寫在 [backend/.env.example](backend/.env.example)。

### 前端
```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

### 測試與檢查

CI 跑的就是下面這些，推上去前可以先在本機跑一次。

```bash
cd backend
pip install -r requirements-dev.txt
ruff check .                      # lint，規則在 ruff.toml
pytest
pip-audit -r requirements.txt     # 套件漏洞
```

```bash
cd frontend
npm run lint                      # ESLint，有 warning 也算失敗
npm test
npx tsc --noEmit
npm audit                         # 套件漏洞
```

Lint 只在確定是刻意的寫法時才豁免，要在那一行寫 `eslint-disable-next-line <規則> -- <原因>`（前端）或 `# noqa: <規則>`（後端）並說明原因。

## 系統架構

完整說明見 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**，9 張分流程的 Mermaid 圖在 [`docs/flows/`](docs/flows/)，合併成一張的大圖在 [docs/architecture-flow.md](docs/architecture-flow.md)。

```mermaid
flowchart LR
    A([帳號]) --> B([Onboarding\n建立 Persona])
    B --> C([Dashboard\n月曆])
    C --> D[Claude\n內容規劃]
    D --> E[Replicate\n生圖]
    C --> F([聊天發文\n問答 → 長文])
    E --> G([審核與重繪])
    F --> H([排進日曆])
    G --> I([使用者自行分享])
    H --> I
```

## 相關連結

- [原始 MVP Epic](https://github.com/brunella328/my-first-business/issues/25)（已關閉）
- [聊天發文 Epic](https://github.com/brunella328/virtual-prism/issues/4)
- [執行追蹤 Project](https://github.com/users/brunella328/projects/4)
