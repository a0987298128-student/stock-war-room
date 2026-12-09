import json
import sys
import os
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
if mode not in ("daily", "weekly"):
    raise ValueError("Mode must be 'daily' or 'weekly'")

client = genai.Client()

# 1. 免費抓取 Google News RSS 最新台美股與總經即時新聞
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
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_data = resp.read()
                root = ET.fromstring(xml_data)
                for item in root.findall(".//item")[:6]:
                    title = item.find("title").text if item.find("title") is not None else ""
                    pub_date = item.find("pubDate").text if item.find("pubDate") is not None else ""
                    news_items.append(f"- [{pub_date}] {title}")
        except Exception as e:
            print(f"抓取新聞略過 ({q}): {e}")
    return "\n".join(news_items)

print("正在透過免費新聞源彙整最新台美股市場情報...")
latest_news_context = fetch_market_news()

tw_tz = timezone(timedelta(hours=8))
now_str = datetime.now(tw_tz).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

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

{base_prompt}
"""

# 2. 使用最新且配額最充裕的 gemini-3.8-flash，並強制輸出合法 JSON
target_model = "gemini-3.8-flash"
print(f"呼叫模型：{target_model} 進行五層深度分析...")

response = client.models.generate_content(
    model=target_model,
    contents=full_prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.2,
    ),
)

if not response.text:
    raise RuntimeError("模型未回傳文字內容，請檢查提示詞或安全設定。")

new_section_data = json.loads(response.text.strip())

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
