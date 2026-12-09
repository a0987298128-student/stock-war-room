import json
import sys
import os
import re
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
if mode not in ("daily", "weekly"):
    raise ValueError("Mode must be 'daily' or 'weekly'")

# 單次請求逾時設為 30 秒
client = genai.Client(http_options=types.HttpOptions(timeout=30000))

def fetch_market_news():
    queries = [
        "美股 道瓊 標普 費半 台積電ADR 收盤",
        "台股 加權指數 外資 投信 買賣超 台指期",
        "美債殖利率 新台幣匯率 央行 利率",
        "NVDA AVGO MU AI半導體 光通訊 記憶體"
    ]
    news_items = []
    for q in queries:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                xml_data = resp.read()
                root = ET.fromstring(xml_data)
                for item in root.findall(".//item")[:5]:
                    title = item.find("title").text if item.find("title") is not None else ""
                    pub_date = item.find("pubDate").text if item.find("pubDate") is not None else ""
                    news_items.append(f"- [{pub_date}] {title}")
        except Exception as e:
            print(f"抓取新聞略過 ({q}): {e}", flush=True)
    return "\n".join(news_items)

def parse_json_safely(raw_text: str) -> dict:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            return json.loads(match.group(0))
        raise

print("1. 正在彙整最新台美股市場情報...", flush=True)
latest_news_context = fetch_market_news()

tw_tz = timezone(timedelta(hours=8))
now_dt = datetime.now(tw_tz)
now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
date_key = now_dt.strftime("%Y-%m-%d")

prompt_file = "daily_prompt.txt" if mode == "daily" else "weekly_prompt.txt"
with open(prompt_file, "r", encoding="utf-8") as f:
    base_prompt = f.read()

full_prompt = f"""
當前分析時間：{now_str}

【最新抓取到的市場即時新聞與數據線索】
{latest_news_context}

【任務指令】
請根據上述最新市場新聞線索與你的金融專業推演，執行以下分析架構。
若特定個股在新聞線索中無最新報價，請依據該板塊與龍頭股的連動邏輯進行專業結構化研判，切勿留空或拒絕回答。
請務必輸出合法且完整的 JSON 物件。

{base_prompt}
"""

candidate_models = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-2.5-flash-lite",
]

parsed_result = None

# 第一輪：啟用 response_mime_type="application/json"，每模型最多重試 2 次
for model_name in candidate_models:
    for attempt in range(1, 3):
        try:
            print(f"2. [JSON模式] 呼叫 {model_name}（第 {attempt} 次）...", flush=True)
            resp = client.models.generate_content(
                model=model_name,
                contents=full_prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            if resp and resp.text:
                parsed_result = parse_json_safely(resp.text)
                print(f"✅ {model_name} 成功產出合法 JSON！", flush=True)
                break
        except Exception as e:
            print(f"⚠️ {model_name} 第 {attempt} 次失敗（{type(e).__name__}）", flush=True)
            time.sleep(3 * attempt)
    if parsed_result is not None:
        break

# 第二輪備援：若嚴格 JSON 模式仍遇到伺服器忙碌，改用一般文字模式再擷取 JSON
if parsed_result is None:
    for model_name in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite"]:
        try:
            print(f"3. [一般模式備援] 呼叫 {model_name} ...", flush=True)
            resp = client.models.generate_content(
                model=model_name,
                contents=full_prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                ),
            )
            if resp and resp.text:
                parsed_result = parse_json_safely(resp.text)
                print(f"✅ {model_name}（一般模式）成功產出並解析 JSON！", flush=True)
                break
        except Exception as e:
            print(f"⚠️ {model_name} 一般模式亦失敗（{type(e).__name__}）", flush=True)
            time.sleep(3)

if parsed_result is None:
    raise RuntimeError("目前 Google 模型伺服器整體高負載，建議稍後 3～5 分鐘再執行一次。")

existing_data = {"daily": None, "weekly": None, "history": []}
if os.path.exists("data.json"):
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            loaded = json.load(f)
            existing_data["daily"] = loaded.get("daily")
            existing_data["weekly"] = loaded.get("weekly")
            existing_data["history"] = loaded.get("history", [])
    except Exception:
        pass

existing_data[mode] = {
    "last_updated": now_str,
    "content": parsed_result
}

if mode == "daily":
    summary_entry = {
        "date": date_key,
        "updated_at": now_str,
        "macro_highlights": parsed_result.get("layer1_macro", {}).get("indicators", [])[:3],
        "macro_transmission": parsed_result.get("layer1_macro", {}).get("transmission", [])[:2],
        "chips_summary": parsed_result.get("layer2_chips", {}).get("market_view", [])[:2],
        "stock_picks": parsed_result.get("layer2_chips", {}).get("stock_picks", [])[:3],
        "bull_scenario": parsed_result.get("layer5_strategy", {}).get("bull_scenario", [])[:1],
        "bear_scenario": parsed_result.get("layer5_strategy", {}).get("bear_scenario", [])[:1],
        "full_content": parsed_result
    }
    history_list = [h for h in existing_data["history"] if h.get("date") != date_key]
    history_list.insert(0, summary_entry)
    existing_data["history"] = history_list[:60]

with open("data.json", "w", encoding="utf-8") as f:
    json.dump(existing_data, f, ensure_ascii=False, indent=2)

print(f"[{mode.upper()}] 成功更新資料與歷史存檔：{now_str}", flush=True)
