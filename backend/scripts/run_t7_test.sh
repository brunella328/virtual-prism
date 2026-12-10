#!/bin/bash
# T7 快速測試一鍵啟動腳本

echo "🐺 T7 - InstantID 參數測試"
echo "=========================================="
echo "⚠️  InstantID 已於 2026-02-27 淘汰，改用 flux-kontext-max。"
echo "⚠️  這支探測的是已不再使用的模型路徑，跑它只會花錢驗證既有決定。"
echo "⚠️  現行的真實感掃描請用 scripts/sweep_realism_params.py。"
echo ""

# 切換到 backend 目錄
cd "$(dirname "$0")/.." || exit 1

# 檢查 .env
if [ ! -f ".env" ]; then
    echo "❌ 錯誤: .env 檔案不存在"
    exit 1
fi

# 檢查 API Token
if ! grep -q "REPLICATE_API_TOKEN" .env; then
    echo "❌ 錯誤: REPLICATE_API_TOKEN 未設定"
    exit 1
fi

echo "✅ 環境檢查通過"
echo ""

# 執行探測腳本
python scripts/probe_instantid_quick.py
