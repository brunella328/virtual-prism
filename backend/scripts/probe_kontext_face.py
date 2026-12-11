"""
flux-kontext-max 人臉一致性測試
策略：把參考臉照 + 場景 prompt 餵給 kontext-max（它的 input_image 會保留人物特徵）

測試 3 個場景，確認同一張臉能否在不同場景中保持一致：
- 場景 1：咖啡廳（cafe）
- 場景 2：街道（street）
- 場景 3：辦公室（office）

使用 REFERENCE_FACE_URL 作為基礎臉孔

生圖一律走 comfyui_service.generate_image_kontext，不自己組 Replicate 請求
（#612）。這樣 service 層換模型或改參數時，這支探測的就是 production 實際
跑的東西；自帶一份 payload 會讓它悄悄繼續測舊的，給出誤導的結論。

⚠️ 這不是自動化測試，不要讓 pytest 收集它。
   會呼叫 Replicate 真的生圖、需要 REPLICATE_API_TOKEN、打外部網路。
   檔名與函式名刻意避開 test_*（brunella328/my-first-business#609）。
   參見 tests/test_no_stray_test_files.py 與 pytest.ini。
"""
import asyncio
import json
import os
import sys
from datetime import datetime

sys.path.append(os.path.dirname(os.path.dirname(__file__)))

from app.services.comfyui_service import generate_image_kontext  # noqa: E402

REPLICATE_API_TOKEN = os.getenv("REPLICATE_API_TOKEN", "")

# 與 T7 測試相同的參考臉孔
REFERENCE_FACE_URL = "https://images.unsplash.com/photo-1544005313-94ddf0286df2?w=800"

# POC 驗證過的 cafe preset（亞洲人版）
POC_CAFE_PRESET = (
    "This young East Asian woman with monolid eyes, straight black hair, and light skin "
    "sitting at a messy Taipei coffee shop, caught mid-sentence with mouth slightly open, "
    "glistening forehead with light perspiration, cheap oxidized silver necklace, small mole on cheek, "
    "wrinkled t-shirt with coffee stain, messy hair strands stuck to face, eyes looking at menu off-camera, "
    "shot on iPhone with wide-angle distortion, harsh overhead fluorescent creating uneven lighting, "
    "half face in shadow, cluttered cafe background visible, cups and bags on table, "
    "social media compression artifacts"
)

# 街道場景（亞洲人版）
STREET_PRESET = (
    "This young East Asian woman with monolid eyes, straight black hair, and light skin "
    "walking on a busy Taipei street, looking down at phone, "
    "slightly squinting in bright daylight, wearing casual hoodie, hair slightly messy from wind, "
    "earphones in, cheap tote bag on shoulder, blurred pedestrians and storefronts in background, "
    "shot on iPhone candid street photography, harsh midday sunlight casting shadows under eyes, "
    "slight motion blur, social media compression artifacts, unedited mobile upload"
)

# 辦公室場景（亞洲人版）
OFFICE_PRESET = (
    "This young East Asian woman with monolid eyes, straight black hair, and light skin "
    "at a cluttered office desk, staring at laptop screen with tired eyes, "
    "slight eye bags, hair in loose messy bun, wearing wrinkled blouse, coffee cup beside keyboard, "
    "sticky notes on monitor, fluorescent office lighting creating flat harsh shadows, "
    "shot on iPhone from slightly above, blurred open-plan office background, "
    "social media compression artifacts, candid unposed moment"
)

SCENES = [
    ("cafe", POC_CAFE_PRESET),
    ("street", STREET_PRESET),
    ("office", OFFICE_PRESET),
]

SEED = 42


async def run_scene(scene_name: str, prompt: str, output_dir: str) -> dict:
    """
    跑單一場景。生圖交給 service，這裡只負責報告。

    endpoint、headers、payload、429 retry、polling 全在
    comfyui_service.generate_image_kontext 裡，這支不複製任何一份。
    """
    print(f"⏳ 場景：{scene_name} ...")
    try:
        image_url = await generate_image_kontext(
            face_image_url=REFERENCE_FACE_URL,
            prompt=prompt,
            seed=SEED,
        )
        if image_url:
            result = {"scene": scene_name, "image_url": image_url, "success": True}
            print(f"  ✅ → {image_url}")
        else:
            # service 在 token 缺失或重試用盡時回傳空字串
            result = {
                "scene": scene_name,
                "image_url": None,
                "success": False,
                "error": "generate_image_kontext 回傳空字串"
                         "（REPLICATE_API_TOKEN 未設定，或 429 重試用盡）",
            }
            print(f"  ❌ → {result['error']}")
    except Exception as e:
        result = {"scene": scene_name, "image_url": None, "success": False, "error": str(e)}
        print(f"  ❌ → {e}")

    with open(f"{output_dir}/{scene_name}.json", "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return result


async def run():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = f"test_results/kontext_face_{timestamp}"
    os.makedirs(output_dir, exist_ok=True)

    print("🔬 flux-kontext-max 人臉一致性測試")
    print(f"📸 3 個場景：{[s for s, _ in SCENES]}")
    print(f"🎯 策略：input_image = 參考臉照，prompt = 場景描述")
    print(f"💰 會生成 {len(SCENES)} 張圖，產生 Replicate 費用")
    print("   實際單價請查 https://replicate.com/black-forest-labs/flux-kontext-max")
    print()

    results = []
    for i, (scene_name, prompt) in enumerate(SCENES):
        r = await run_scene(scene_name, prompt, output_dir)
        results.append(r)
        if i < len(SCENES) - 1:
            print(f"  ⏱ 等 10s 避免 rate limit...")
            await asyncio.sleep(10)

    summary = {
        "test_time": timestamp,
        "model": "flux-kontext-max",
        "strategy": "input_image=reference_face",
        "reference_face": REFERENCE_FACE_URL,
        "seed": SEED,
        "results": results,
    }
    with open(f"{output_dir}/summary.json", "w") as f:
        json.dump(summary, f, indent=2)

    print()
    print("📊 結果：")
    for r in results:
        status = "✅" if r["success"] else "❌"
        print(f"  {status} {r['scene']} → {r.get('image_url', r.get('error'))}")
    print(f"\n📁 {output_dir}/summary.json")
    return summary


if __name__ == "__main__":
    if not REPLICATE_API_TOKEN:
        print("❌ 未設定 REPLICATE_API_TOKEN")
        exit(1)
    asyncio.run(run())
