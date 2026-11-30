"""毎日の収集。

  python -m collector.main            … 全ソースを収集して data/ を更新
  python -m collector.main --only jbpa,nta   … 指定したソースだけ（取得テスト用）
  python -m collector.main --dry-run  … data/ を書き換えずに結果だけ表示

出力
  data/items.json   … 集めた記事（keep_days 日分）。点数・当たった資格/テーマ・初めて見た日つき
  data/laws.json    … 見張っている法令の改正と施行日
  data/runlog.json  … 直近の実行結果（ソースごとの件数・エラー・所要時間）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests
import yaml

from . import extract, laws as lawmod
from .dates import today_jst
from .score import IMPORTANT_AT, is_excluded, load_rules, score_text

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"


# ---------------------------------------------------------------- 取得
class Fetcher:
    def __init__(self, settings: dict):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = settings.get("user_agent", "gyokai-dashboard/1.0")
        self.timeout = settings.get("timeout_sec", 15)

    def get(self, url: str) -> tuple[str, str]:
        r = self.s.get(url, timeout=self.timeout)
        r.raise_for_status()
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        return r.text, r.url


def collect_source(src: dict, fetch: Fetcher, settings: dict) -> tuple[list[extract.Entry], str]:
    """1ソース分の記事を取る。戻り値は (記事, 取り方の説明)。"""
    entries, how = _collect_entries(src, fetch, settings)
    if src.get("kind") == "issue":
        # 号ごとの見出し枠：新しい2号分は記事ページを開いて本文（各面の見出し）を取る
        for e in entries[:2]:
            try:
                text, _ = fetch.get(e.url)
                body = extract.article_text(text)
                if len(body) > len(e.summary):
                    e.summary = body
            except Exception:
                pass
    return entries, how


def _collect_entries(src: dict, fetch: Fetcher, settings: dict) -> tuple[list[extract.Entry], str]:
    max_items = src.get("max_items", 50)
    min_len = src.get("min_title_length", settings.get("min_title_length", 8))
    kind = src.get("type", "auto")

    # 先に試すRSS
    for feed_url in src.get("feeds", []) or []:
        try:
            text, final = fetch.get(feed_url)
            if extract.looks_like_feed(text):
                entries = extract.parse_feed(text, final)
                if entries:
                    return entries[:max_items], f"RSS {feed_url}"
        except requests.RequestException:
            pass

    text, final = fetch.get(src["url"])
    if kind == "rss" or extract.looks_like_feed(text):
        return extract.parse_feed(text, final)[:max_items], "RSS"

    if kind == "auto":
        for feed_url in extract.find_feed_links(text, final)[:2]:
            try:
                ftext, ffinal = fetch.get(feed_url)
                if extract.looks_like_feed(ftext):
                    entries = extract.parse_feed(ftext, ffinal)
                    if entries:
                        return entries[:max_items], f"RSS（ページ内で発見）{feed_url}"
            except requests.RequestException:
                pass

    pages = [(text, final)]
    if src.get("follow"):
        for u in extract.find_follow_links(text, final, src["follow"]):
            try:
                pages.append(fetch.get(u))
            except requests.RequestException:
                pass
        if len(pages) > 1:
            pages = pages[1:]          # 一覧ページそのものではなく、開いた先を使う
    entries: list[extract.Entry] = []
    for ptext, pfinal in pages:
        entries += extract.parse_html(ptext, pfinal, dates=src.get("dates", "required"),
                                      scope=src.get("scope"), min_title_length=min_len,
                                      max_items=max_items)
    return entries[:max_items], "ページ解析"


# ---------------------------------------------------------------- 保存
def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def item_id(source_id: str, url: str, title: str) -> str:
    return hashlib.sha1(f"{source_id}|{url}|{title}".encode()).hexdigest()[:16]


def make_item(src: dict, title: str, url: str, published: date | None, today: date,
              score: float, labels: list[str], baseline: bool, extra: dict | None = None,
              summary: str = "") -> dict:
    it = {
        "id": item_id(src["id"], url, title),
        "source": src["id"],
        "source_name": src["name"],
        "group": src.get("group", ""),
        "kind": src.get("kind", "news"),
        "title": title,
        "url": url,
        "date": published.isoformat() if published else None,
        "first_seen": today.isoformat(),
        "score": round(score, 1),
        "important": score >= IMPORTANT_AT,
        "labels": labels,
        "baseline": baseline,     # 初回取得時に既にあった記事（新着扱いしない）
        "summary": summary[:1500] if src.get("kind") == "issue" else summary[:200],
    }
    if extra:
        it.update(extra)
    return it


# ---------------------------------------------------------------- 法令
def run_laws(cfg: dict, fetch: Fetcher, store: dict, today: date, log: dict) -> list[dict]:
    lc = cfg.get("laws") or {}
    if not lc.get("enabled"):
        return []
    watch = lawmod.load_watchlist(CONFIG)
    t0 = time.time()
    rows, errors, checked = [], [], []
    for d in lawmod.dates_to_check(store, today, lc.get("catch_up_days", 14)):
        try:
            text, _ = fetch.get(lc["api"].format(date=d.strftime("%Y%m%d")))
            got = lawmod.parse_update_xml(text)
            rows += got
            checked.append(d)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                checked.append(d)          # その日は更新なし
            else:
                errors.append(f"{d}: HTTP {e.response.status_code if e.response is not None else '?'}")
        except Exception as e:
            errors.append(f"{d}: {e.__class__.__name__}")
    method = "API"
    if not checked and lc.get("fallback_page"):
        try:
            text, _ = fetch.get(lc["fallback_page"])
            from bs4 import BeautifulSoup
            rows = lawmod.parse_update_page(BeautifulSoup(text, "lxml").get_text(" "))
            method = "更新ページ（予備）"
            checked.append(today)
        except requests.RequestException as e:
            errors.append(f"予備: {e.__class__.__name__}")
    if not checked:
        method = "取得できず"
    events = lawmod.record_updates(store, rows, watch, today)
    events += lawmod.due_reminders(store, today, lc.get("remind_days", [90, 30]))
    if checked:
        store["laws_checked_until"] = max(checked).isoformat()
    log["laws"] = {"method": method, "rows": len(rows), "events": len(events),
                   "errors": errors, "sec": round(time.time() - t0, 1)}
    return events


# ---------------------------------------------------------------- 本体
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="カンマ区切りのソースid")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--today", help="日付を指定（テスト用、yyyy-mm-dd）")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load((CONFIG / "sources.yaml").read_text(encoding="utf-8"))
    settings = cfg.get("settings", {})
    rules = load_rules(CONFIG)
    today = date.fromisoformat(args.today) if args.today else today_jst()
    only = set(args.only.split(",")) if args.only else None

    items: list[dict] = load_json(DATA / "items.json", [])
    store: dict = load_json(DATA / "laws.json", {})
    known = {it["id"] for it in items}
    by_id = {it["id"]: it for it in items}
    known_sources = {it["source"] for it in items}
    fetch = Fetcher(settings)
    sources = [s for s in cfg["sources"] if s.get("enabled", True) and (not only or s["id"] in only)]
    log = {"run_at": today.isoformat(), "sources": {}}

    def work(src):
        t0 = time.time()
        try:
            entries, how = collect_source(src, fetch, settings)
            return src, entries, how, None, time.time() - t0
        except Exception as e:  # 1つの失敗で全体を止めない
            return src, [], "", f"{e.__class__.__name__}: {e}"[:200], time.time() - t0

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(work, sources))

    new_items: list[dict] = []
    for src, entries, how, err, sec in results:
        baseline = src["id"] not in known_sources
        kept = dropped_excluded = dropped_unmatched = 0
        samples: list[str] = []
        for e in entries:
            title = e.title
            if is_excluded(title, src, settings):
                dropped_excluded += 1
                if len(samples) < 6:
                    samples.append(f"除外  {title}")
                continue
            score, labels, matched = score_text(f"{title} {e.summary}", rules, src)
            if src.get("require_match") and not matched:
                dropped_unmatched += 1
                if len(samples) < 6:
                    samples.append(f"対象外 {e.date or '日付なし'} {title}")
                continue
            if len(samples) < 6:
                samples.append(f"[{score:.1f}] {e.date or '日付なし'} {title}" + (f" ｜{'・'.join(labels)}" if labels else ""))
            it = make_item(src, title, e.url, e.date, today, score, labels, baseline, summary=e.summary)
            if it["id"] in known:
                # 号ごとの見出し枠は、本文がより長く取れたら差し替える
                if src.get("kind") == "issue" and it["id"] in by_id and len(it["summary"]) > len(by_id[it["id"]].get("summary", "")):
                    by_id[it["id"]]["summary"] = it["summary"]
                continue
            known.add(it["id"])
            new_items.append(it)
            kept += 1
        log["sources"][src["id"]] = {
            "name": src["name"], "how": how, "found": len(entries), "new": kept,
            "excluded": dropped_excluded, "unmatched": dropped_unmatched,
            "error": err, "sec": round(sec, 1), "baseline": baseline and kept > 0,
            "samples": samples,
        }

    law_src = {"id": "laws", "name": "法令の改正（e-Gov）", "group": "法令・制度", "kind": "law"}
    if not only or "laws" in only:
        for ev in run_laws(cfg, fetch, store, today, log):
            w = {"高": 3, "中": 2, "低": 1}.get(ev["weight"], 2)
            it = make_item(law_src, ev["title"], ev["url"], today, today, float(w) + 1,
                           [ev["theme"]], False,
                           {"law_event": ev["law_event"], "days_left": ev["days_left"]})
            it["id"] = item_id("laws", ev["url"], ev["title"])
            if it["id"] not in known:
                known.add(it["id"])
                new_items.append(it)

    # 古いものを捨てる
    cutoff = (today - timedelta(days=settings.get("keep_days", 120))).isoformat()
    items = [it for it in items + new_items if it["first_seen"] >= cutoff]
    items.sort(key=lambda it: (it["first_seen"], it.get("date") or "", it["score"]), reverse=True)

    print_summary(log, new_items, show_samples=args.dry_run)
    if not args.dry_run:
        save_json(DATA / "items.json", items)
        save_json(DATA / "laws.json", store)
        for s in log["sources"].values():
            s.pop("samples", None)
        save_json(DATA / "runlog.json", log)
    return 0


def print_summary(log: dict, new_items: list[dict], show_samples: bool = False) -> None:
    print(f"== 収集 {log['run_at']} ==")
    for sid, s in log["sources"].items():
        mark = "×" if s["error"] else ("△" if s["found"] == 0 else "○")
        line = f"{mark} {s['name']}: 取得{s['found']} 新規{s['new']}"
        if s["excluded"]:
            line += f" 除外{s['excluded']}"
        if s["unmatched"]:
            line += f" 対象外{s['unmatched']}"
        line += f"（{s['how'] or '-'}, {s['sec']}秒）"
        if s["error"]:
            line += f" エラー: {s['error']}"
        if s["baseline"]:
            line += " ※初回のため新着扱いしない"
        print(line)
        if show_samples:
            for smp in s.get("samples", []):
                print(f"      {smp}")
    if "laws" in log:
        l = log["laws"]
        print(f"法令: {l['method']} 更新{l['rows']}件 通知{l['events']}件 {'エラー: ' + '; '.join(l['errors']) if l['errors'] else ''}")
    imp = [it for it in new_items if it["important"] and not it["baseline"]]
    print(f"-- 新しい重要記事 {len(imp)}件 --")
    for it in imp[:20]:
        print(f"  [{it['score']}] {it['source_name']}｜{it['title']}｜{'・'.join(it['labels'])}")


if __name__ == "__main__":
    sys.exit(main())
