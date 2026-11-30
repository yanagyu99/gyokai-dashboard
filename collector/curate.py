"""週1回の選別。直近1週間に集めた記事から、AI（Gemini）が重要な記事を選び、一言の要約を付ける。

  python -m collector.curate             … data/weekly.json を作る
  python -m collector.curate --dry-run   … 保存せずに結果を表示

- APIキーは環境変数 GEMINI_API_KEY から読む（GitHub の Secrets に登録する）
- キーがない・上限に達した・応答がおかしいときは、キーワードの点数順に選ぶ（要約は付かない）
- AIに渡すのは公開されている見出しと冒頭の数行だけ
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

import requests

from .dates import JST, today_jst
from .main import DATA, load_json, save_json

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 先頭から順に試す（無料枠で使えるモデル）。環境変数 GEMINI_MODEL で変えられる
DEFAULT_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
DAYS = 7
MAX_CANDIDATES = 150
PICKS = 12

PROMPT = """あなたは実用書・資格試験書を出している出版社の編集者向けに、1週間分の業界ニュースを選ぶ担当です。
次の候補から、編集の仕事に影響が大きいものを最大{picks}件選び、重要な順に並べてください。

【重視するもの（上ほど重要）】
1. 資格試験の制度変更（出題範囲・出題基準・試験日程・受験料・CBT化・合格基準など）。改訂の判断に直結する
2. 法令・制度の改正（税制、労働・社会保険、医療・介護の報酬、不動産、旅行業、著作権など）。決定・施行日・意見募集
3. 出版業界の大きな動き（流通、取次・書店、AIと著作権、主要な出版社の動向）
4. 出版実務に役立つセミナー・説明会（無料・要申込の別がわかればなおよい）

【選ばないもの】
- 人事、訃報、ランキング、イベントの開催報告、読み物
- 候補の中で同じ話題が重複している場合は、より詳しい1件だけ

【書き方のきまり】
- reason は「なぜ編集者が見るべきか」を40字以内の日本語で。候補に書かれていない事実（日付・数字・固有名詞）は足さない
- 候補の id はそのまま返す。候補にない id を作らない
- overview は今週の全体の傾向を、候補に書かれている範囲で2文以内にまとめる

【出力】次の形のJSONだけを返す。
{{"overview": "...", "picks": [{{"id": "...", "reason": "..."}}]}}

【候補】
{candidates}
"""


def week_candidates(items: list[dict], today: date, days: int = DAYS) -> list[dict]:
    since = (today - timedelta(days=days)).isoformat()
    cands = [it for it in items
             if it["first_seen"] > since and not it.get("baseline") and it.get("kind") != "issue"]
    cands.sort(key=lambda it: (it["score"], it["first_seen"]), reverse=True)
    return cands[:MAX_CANDIDATES]


def build_prompt(cands: list[dict], picks: int = PICKS) -> str:
    lines = []
    for it in cands:
        line = f"- id={it['id']} | {it['source_name']} | {it.get('date') or it['first_seen']} | {it['title']}"
        if it.get("labels"):
            line += f" | 分類: {'・'.join(it['labels'][:3])}"
        if it.get("summary"):
            line += f" | 冒頭: {it['summary'][:120]}"
        lines.append(line)
    return PROMPT.format(picks=picks, candidates="\n".join(lines))


def parse_response(text: str, valid_ids: set[str], picks: int = PICKS) -> dict | None:
    """AIの応答（JSON）を読む。形がおかしい・候補にない id は捨てる。"""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    out, seen = [], set()
    for p in data.get("picks", []) or []:
        pid = str(p.get("id", "")).strip()
        if pid in valid_ids and pid not in seen:
            seen.add(pid)
            out.append({"id": pid, "reason": str(p.get("reason", "")).strip()[:80]})
        if len(out) >= picks:
            break
    if not out:
        return None
    return {"overview": str(data.get("overview", "")).strip()[:200], "picks": out}


def call_gemini(prompt: str, key: str, models: list[str], timeout: int = 90) -> tuple[str, str]:
    """(応答テキスト, 使ったモデル) を返す。全部失敗したら例外。"""
    last = None
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}
    for model in models:
        try:
            r = requests.post(API.format(model=model), json=body, timeout=timeout,
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            r.raise_for_status()
            data = r.json()
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
            return text, model
        except Exception as e:  # 次のモデルを試す
            last = f"{model}: {e.__class__.__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}".strip()
    raise RuntimeError(last or "no model")


def fallback(cands: list[dict], picks: int = PICKS) -> dict:
    out = []
    for it in cands[:picks]:
        out.append({"id": it["id"], "reason": "・".join(it.get("labels", [])[:2])})
    return {"overview": "", "picks": out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--today")
    args = ap.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else today_jst()

    items = load_json(DATA / "items.json", [])
    cands = week_candidates(items, today)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    models = [m.strip() for m in os.environ.get("GEMINI_MODEL", "").split(",") if m.strip()] or DEFAULT_MODELS

    result, method, note = None, "keywords", ""
    if not cands:
        result, note = {"overview": "", "picks": []}, "今週の候補なし"
    elif not key:
        note = "APIキー未設定のためキーワード順"
    else:
        try:
            text, model = call_gemini(build_prompt(cands), key, models)
            result = parse_response(text, {c["id"] for c in cands})
            if result:
                method, note = "ai", model
            else:
                note = "AIの応答を読めなかったためキーワード順"
        except Exception as e:
            note = f"AIを使えなかったためキーワード順（{e}）"[:200]
    if result is None:
        result = fallback(cands)

    weekly = {
        "week_end": today.isoformat(),
        "week_start": (today - timedelta(days=DAYS - 1)).isoformat(),
        "generated_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "method": method,          # ai = AIが選んだ / keywords = キーワードの点数順
        "note": note,
        "candidates": len(cands),
        **result,
    }
    print(f"== 週次選別 {weekly['week_start']}〜{weekly['week_end']} ==")
    print(f"方法: {method}（{note}） 候補{len(cands)}件 → {len(result['picks'])}件")
    by_id = {c["id"]: c for c in cands}
    for p in result["picks"]:
        it = by_id.get(p["id"], {})
        print(f"  - {it.get('title', p['id'])} ｜ {p['reason']}")
    if result.get("overview"):
        print(f"概要: {result['overview']}")
    if not args.dry_run:
        save_json(DATA / "weekly.json", weekly)
    return 0


if __name__ == "__main__":
    sys.exit(main())
