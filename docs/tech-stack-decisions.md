# 技術棧決策記錄 (ADR)

> **⚠️ 這是 2026-02-18 的歷史決策記錄，不是現況。** 內文保留原樣以便追溯當時的判斷。
> 現行技術棧見 [README](../README.md#技術棧) 與 [ARCHITECTURE.md](ARCHITECTURE.md#技術棧)。
>
> | 當時的決策 | 後來 |
> |---|---|
> | Next.js 14 | 2026-12-10 升到 15.5.29（修 critical advisories）；2026-12-16 升到 16.5.2 |
> | PostgreSQL | 從未採用；資料存在 JSON 檔案（2026-12-16 移除沒用到的 `sqlalchemy`、`asyncpg`） |
> | Pinecone | 從未採用（2026-12-16 移除沒用到的 `pinecone-client`） |
> | ComfyUI + SDXL/Flux（本地） | 改用 Replicate 託管的 `flux-kontext-max`／`flux-dev-realism`；InstantID 於 2026-02-27 淘汰 |
> | GPT-4o（視覺反推） | 改用 Claude Vision，沒有使用 OpenAI（2026-12-16 移除沒用到的 `openai`） |
> | Instagram Graph API | 2026-03-15 整個移除（commit `f7789a0`），改為使用者以 Web Share 自行分享 |
> | Interaction Hub（自動回覆）模組 | 隨 Instagram 整合一併移除 |
> | Vercel／Railway 部署 | repo 內只有 `backend/Dockerfile`，沒有平台設定檔可佐證 |

**日期**：2026-02-18
**狀態**：已確認（T0 執行）

## 決策

| 層次 | 技術選型 | 決策理由 |
|------|----------|---------|
| 前端 | Next.js 14 (TypeScript) | SSR 支援、Vercel 一鍵部署、生態系成熟 |
| 後端 | Python FastAPI | AI/ML 生態最豐富，與 ComfyUI/OpenAI SDK 整合最順 |
| 關係型 DB | PostgreSQL | 儲存人設卡、內容草稿、排程任務 |
| Vector DB | Pinecone | 管理型服務，免維運，適合 MVP 快速驗證 |
| 生圖引擎 | ComfyUI + SDXL/Flux | 本地可控，支援 LoRA/Embedding，API 呼叫靈活 |
| LLM | Claude 3.5 Sonnet（主）/ GPT-4o（視覺反推）| Claude 文字能力強；GPT-4o Vision 圖片分析 |
| IG 串接 | Instagram Graph API | 官方 API，支援排程發布 |
| 前端部署 | Vercel | Next.js 原生支援，免設定 |
| 後端部署 | Docker + Railway | 容器化方便遷移 |

## MVP 範圍界定

**包含**：三模組（Genesis Engine + Life Stream + Interaction Hub）
**不含**：付費機制（拆到 MMVP）、TikTok 串接（拆到 v2）、虛擬衣櫥（DP-2）
