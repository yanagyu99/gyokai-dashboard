"""法令の改正を見張る。

e-Gov法令検索の「更新法令一覧取得API」で、その日に更新された法令（改正が決まった法令）を取り、
見張る法令の一覧（config/laws.csv）に入っているものだけを記録する。
記録した施行日をもとに、施行の 90日前（3か月前）と 30日前（1か月前）に知らせる。
"""
from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .dates import find_date, parse_compact


@dataclass(frozen=True)
class WatchLaw:
    name: str
    exact: bool
    theme: str
    weight: str


def load_watchlist(config_dir: Path) -> list[WatchLaw]:
    out = []
    with open(config_dir / "laws.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out.append(WatchLaw(row["法令名"].strip(), row["一致の仕方"].strip() != "部分", row["テーマ"].strip(), row["重み"].strip()))
    return out


def match_watch(law_name: str, watch: list[WatchLaw]) -> WatchLaw | None:
    name = re.sub(r"[（(].*?[）)]$", "", law_name).strip()   # 末尾の法令番号のかっこを外す
    for w in watch:
        if (w.exact and name == w.name) or (not w.exact and w.name in name):
            return w
    return None


def parse_update_xml(xml_text: str | bytes) -> list[dict]:
    """更新法令一覧（XML）を、法令ごとの dict のリストにする。項目名は API のタグ名のまま。"""
    try:
        root = ET.fromstring(xml_text if isinstance(xml_text, bytes) else xml_text.encode("utf-8"))
    except ET.ParseError:
        return []
    rows = []
    for node in root.iter():
        children = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in node}
        if "LawName" in children and node is not root:
            rows.append(children)
    return rows


# e-Gov法令検索の更新ページ（APIが使えないときの予備）。
# 例:「地方税法(昭和二十五年法律第二百二十六号) 令和9年05月01日施行 令和8年07月06日更新」
_PAGE_ROW = re.compile(r"([^\s　]+?法(?:律)?)\s*[（(][^）)]*[）)]\s*(.+?)\s+(令和\d+年\d{2}月\d{2}日)更新")


def parse_update_page(text: str) -> list[dict]:
    rows = []
    for m in _PAGE_ROW.finditer(text):
        when = m.group(2).strip()
        d = find_date(when) if when.endswith("施行") else None
        rows.append({
            "LawName": m.group(1),
            "EnforcementDate": d.strftime("%Y%m%d") if d else "",
            "EnforcementComment": "" if d else when,
            "UpdateDate": find_date(m.group(3)).strftime("%Y%m%d"),
        })
    return rows


def law_key(row: dict) -> str:
    return "|".join([row.get("LawId") or row.get("LawName", ""), row.get("AmendNo", ""),
                     row.get("EnforcementDate", "") or row.get("EnforcementComment", "")])


def record_updates(store: dict, rows: list[dict], watch: list[WatchLaw], today: date) -> list[dict]:
    """新しく見つかった改正を store['laws'] に足し、「決まった」通知の一覧を返す。"""
    laws = store.setdefault("laws", {})
    events = []
    for row in rows:
        w = match_watch(row.get("LawName", ""), watch)
        if w is None:
            continue
        key = law_key(row)
        if key in laws:
            continue
        enf = parse_compact(row.get("EnforcementDate"))
        rec = {
            "law_name": row.get("LawName", ""),
            "amend_name": row.get("AmendName", ""),
            "promulgation": (parse_compact(row.get("AmendPromulgationDate") or row.get("PromulgationDate")) or today).isoformat(),
            "enforcement_date": enf.isoformat() if enf else None,
            "enforcement_comment": row.get("EnforcementComment", ""),
            "url": row.get("LawUrl") or "https://laws.e-gov.go.jp/",
            "theme": w.theme,
            "weight": w.weight,
            "first_seen": today.isoformat(),
            "notified": ["decided"],
        }
        laws[key] = rec
        events.append(_event(rec, "decided", today))
    return events


def due_reminders(store: dict, today: date, remind_days=(90, 30)) -> list[dict]:
    """施行日が近づいた改正の通知を返す（それぞれ1回だけ）。"""
    events = []
    days_sorted = sorted(remind_days, reverse=True)          # [90, 30]
    for rec in store.get("laws", {}).values():
        if not rec.get("enforcement_date"):
            continue
        enf = date.fromisoformat(rec["enforcement_date"])
        left = (enf - today).days
        if left < 0:
            continue
        # 今の残り日数に当てはまる一番近い通知だけを出す（見つけた時点で30日を切っていれば90日前は出さない）
        due = [d for d in days_sorted if left <= d]
        if not due:
            continue
        tag = f"d{due[-1]}"
        if tag in rec["notified"]:
            continue
        rec["notified"].append(tag)
        events.append(_event(rec, tag, today, left))
    return events


_LABEL = {"decided": "改正が決まりました", "d90": "施行まで約3か月", "d30": "施行まで約1か月"}


def _event(rec: dict, tag: str, today: date, left: int | None = None) -> dict:
    when = rec["enforcement_date"] or rec.get("enforcement_comment") or "施行日未定"
    title = f"【{_LABEL.get(tag, tag)}】{rec['law_name']}（施行：{when}）"
    if rec.get("amend_name"):
        title += f" ― {rec['amend_name']}"
    return {"title": title, "url": rec["url"], "date": today.isoformat(), "law_event": tag,
            "theme": rec["theme"], "weight": rec["weight"], "days_left": left}


def dates_to_check(store: dict, today: date, catch_up_days: int) -> list[date]:
    last = store.get("laws_checked_until")
    start = date.fromisoformat(last) + timedelta(days=1) if last else today - timedelta(days=1)
    start = max(start, today - timedelta(days=catch_up_days))
    out, d = [], start
    while d <= today:
        out.append(d)
        d += timedelta(days=1)
    return out
