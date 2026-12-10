"""
真實感設定網格掃描腳本（人工執行，會花錢）

掃描不同 camera_style 對人臉一致性與真實感的影響，走現行的
flux-kontext-max 路徑（`app.services.comfyui_service.generate_image_kontext`）。

⚠️ 這不是自動化測試，不要讓 pytest 收集它。
   會呼叫 Replicate 真的生圖、需要 REPLICATE_API_TOKEN、打外部網路，
   執行前有互動確認提示。檔名刻意避開 test_*.py。
   參見 tests/test_no_stray_test_files.py 與 pytest.ini。

歷史（brunella328/my-first-business#609）：
本檔原名 test_instantid_params.py，掃描的是 InstantID 的
controlnet_conditioning_scale。但 InstantID 已於 2026-02-27 淘汰
（comfyui_service.py:8「AI 感太重，人臉過度平滑」），改用
flux-kontext-max 取代，而 generate_image_kontext 沒有那個參數
——它的參數全寫死在 payload 裡。

原本的掃描軸因此不存在了。這裡把腳本的「目的」（網格掃描，找出最佳
真實感設定）翻譯到現行架構：掃 camera_style，它是 build_realism_prompt
收的參數，也是 life_stream_service 與 genesis_service 實際在用的
真實感主要旋鈕。矩陣大小與原本相同（5 × 3 × 3 = 45 張）。
"""
import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Dict

sys.path.append(os.path.dirname(os.path.dirname(__file__)))

from app.services.comfyui_service import (  # noqa: E402
    CAMERA_STYLES,
    build_realism_prompt,
    generate_image_kontext,
)

# 掃描軸：直接取 service 的實際清單，避免腳本與真實設定漂移
STYLES_TO_TEST = list(CAMERA_STYLES.keys())

SEEDS = [42, 123, 456]  # 3 個不同 seed

# 測試場景（camera_style 已成為掃描軸，不再寫在這裡）
TEST_SCENARIOS = [
    {
        "name": "gym",
        "character_desc": "young Asian woman, athletic build, fit physique",
        "scene_prompt": "at a gym doing workout, wearing sports bra and leggings, sweaty after exercise",
    },
    {
        "name": "outdoor_park",
        "character_desc": "young Asian woman, athletic build, natural beauty",
        "scene_prompt": "at a park, casual outfit, relaxed pose, natural daylight",
    },
    {
        "name": "cafe_casual",
        "character_desc": "young Asian woman, casual style",
        "scene_prompt": "at a coffee shop, sitting by window, drinking coffee, casual clothes",
    },
]

# 參考人臉圖（需要高品質、正面、光線良好的圖片）
REFERENCE_FACE_URL = "https://images.unsplash.com/photo-1544005313-94ddf0286df2?w=800"


async def run_single_config(
    camera_style: str,
    scenario: Dict,
    seed: int,
    output_dir: str,
) -> Dict:
    """跑單一設定組合（函式名刻意避開 test_*，見檔頭說明）"""

    full_prompt = build_realism_prompt(
        character_desc=scenario["character_desc"],
        scene_prompt=scenario["scene_prompt"],
        camera_style=camera_style,
    )

    print(f"  Running: style={camera_style}, seed={seed}, scene={scenario['name']}")

    try:
        image_url = await generate_image_kontext(
            face_image_url=REFERENCE_FACE_URL,
            prompt=full_prompt,
            seed=seed,
        )

        if not image_url:
            raise RuntimeError(
                "generate_image_kontext 回傳空字串"
                "（通常是 REPLICATE_API_TOKEN 未設定或 API 呼叫失敗）"
            )

        result = {
            "camera_style": camera_style,
            "scenario": scenario["name"],
            "seed": seed,
            "image_url": image_url,
            "prompt": full_prompt,
            "success": True,
            "error": None,
        }

        filename = f"{scenario['name']}_{camera_style}_seed{seed}.json"
        filepath = os.path.join(output_dir, filename)
        with open(filepath, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        print(f"    ✅ Success: {image_url}")
        return result

    except Exception as e:
        print(f"    ❌ Failed: {e}")
        return {
            "camera_style": camera_style,
            "scenario": scenario["name"],
            "seed": seed,
            "image_url": None,
            "prompt": full_prompt,
            "success": False,
            "error": str(e),
        }


async def run_grid_search():
    """執行完整的設定網格掃描"""

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = f"test_results/realism_params_{timestamp}"
    os.makedirs(output_dir, exist_ok=True)

    total = len(STYLES_TO_TEST) * len(TEST_SCENARIOS) * len(SEEDS)

    print("🔬 真實感設定網格掃描（flux-kontext-max）")
    print(f"📁 輸出目錄: {output_dir}")
    print(
        f"🎯 掃描矩陣: {len(STYLES_TO_TEST)} styles"
        f" × {len(TEST_SCENARIOS)} scenarios"
        f" × {len(SEEDS)} seeds = {total} 張圖"
    )
    print()

    all_results = []

    for camera_style in STYLES_TO_TEST:
        print(f"\n📊 camera_style = {camera_style}")

        for scenario in TEST_SCENARIOS:
            print(f"  Scene: {scenario['name']}")

            for seed in SEEDS:
                result = await run_single_config(camera_style, scenario, seed, output_dir)
                all_results.append(result)

                # 避免 API 限速，每次請求間隔 3 秒
                await asyncio.sleep(3)

    summary = {
        "test_time": timestamp,
        "model": "flux-kontext-max",
        "total_tests": len(all_results),
        "success_count": sum(1 for r in all_results if r["success"]),
        "failed_count": sum(1 for r in all_results if not r["success"]),
        "styles_tested": STYLES_TO_TEST,
        "scenarios": [s["name"] for s in TEST_SCENARIOS],
        "seeds": SEEDS,
        "results": all_results,
    }

    summary_path = os.path.join(output_dir, "summary.json")
    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    print("\n✅ 掃描完成！")
    print(f"   成功: {summary['success_count']}")
    print(f"   失敗: {summary['failed_count']}")
    print(f"   報告: {summary_path}")

    return summary


if __name__ == "__main__":
    if not os.getenv("REPLICATE_API_TOKEN"):
        print("❌ 錯誤: 未設定 REPLICATE_API_TOKEN")
        print("請在 .env 檔案中設定 REPLICATE_API_TOKEN")
        sys.exit(1)

    total = len(STYLES_TO_TEST) * len(TEST_SCENARIOS) * len(SEEDS)
    print(f"⚠️  警告: 此掃描將生成 {total} 張圖片，會產生 Replicate 費用")
    print("⚠️  實際單價請查 https://replicate.com/black-forest-labs/flux-kontext-max")
    print()

    confirm = input("是否繼續？(y/N): ")
    if confirm.lower() != "y":
        print("已取消")
        sys.exit(0)

    asyncio.run(run_grid_search())
