import json
import sys
import os
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
if mode not in ("daily", "weekly"):
    raise ValueError("Mode must be 'daily' or 'weekly'")

client = genai.Client()

# 1. 自動偵測你的 API 帳號目前支援的模型
available_models = []
for m in client.models.list():
    name = m.name.replace("models/", "")
    if "gemini" in name and "embedding" not in name and "image" not in name and "veo" not in name:
        available_models.append(name)

print("你的帳號目前支援的模型清單：", available_models)

# 依優先順序挑選最適合的模型
preferred_order = [
    "gemini-3-flash-preview",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]

target_model = next((m for m in preferred_order if m in available_models), None)
if not target_model and available_models:
    target_model = available_models[0]

if not target_model:
    raise RuntimeError("找不到任何可用的 Gemini 文字模型，請檢查 GEMINI_API_KEY 是否正確。")

print(f"本次選用模型：{target_model}")

tw_tz = timezone(timedelta(hours=8))
now_str = datetime.now(tw_tz).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

prompt_file = "daily_prompt.txt" if mode == "daily" else "weekly_prompt.txt"
with open(prompt_file, "r", encoding="utf-8") as f:
    prompt = f.read()

# 2. 優先嘗試啟用 Google Search 聯網搜尋；若免費層限制則自動降級為純模型生成
try:
    response = client.models.generate_content(
        model=target_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            temperature=0.2,
        ),
    )
except Exception as e:
    print(f"聯網搜尋工具呼叫受限（{e}），改用一般模式執行...")
    response = client.models.generate_content(
        model=target_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.2,
        ),
    )

raw_text = response.text.strip()
if raw_text.startswith("```"):
    raw_text = raw_text.strip("`").removeprefix("json").strip()

new_section_data = json.loads(raw_text)

existing_data = {"daily": None, "weekly": None}
if os.path.exists("data.json"):
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            existing_data = json.load(f)
    except Exception:
        pass

existing_data[mode] = {
    "last_updated": now_str,
    "content": new_section_data
}

with open("data.json", "w", encoding="utf-8") as f:
    json.dump(existing_data, f, ensure_ascii=False, indent=2)

print(f"[{mode.upper()}] 成功更新五層深度分析資料：{now_str}")
