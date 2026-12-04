"""法令の改正を見張る（e-Gov 法令API Version 2）。

見張る法律（config/laws.csv）ごとに、まだ施行されていない改正（公布済み＝成立して決まったもの）を調べる。
  - 改正法の名前に、見張っている法律の名前が入っているものだけを残す
    （例：「労働基準法の一部を改正する法律」は残す。ほかの法律の改正にともなう形式的な書き換えは外す）
  - 同じ改正法は1件にまとめる（税制改正の「所得税法等の一部を改正する法律」が、所得税法・租税特別措置法…と
    何件も出ないように）
  - 初めて見つけたとき「改正が決まりました」、施行の約3か月前・約1か月前に知らせる
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

STORE_VERSION = 3
LAW_PAGE = "https://laws.e-gov.go.jp/law/{law_id}"


@dataclass(frozen=True)
class WatchLaw:
    name: str
    theme: str
    weight: str


def load_watchlist(config_dir: Path) -> list[WatchLaw]:
    out = []
    with open(config_dir / "laws.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out.append(WatchLaw(row["法令名"].strip(), row["テーマ"].strip(), row["重み"].strip()))
    return out


def _parse_date(v) -> date | None:
    if not v:
        return None
    m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", str(v))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


# ---------------------------------------------------------------- APIの応答を読む
def pick_law_id(data: dict, name: str) -> str | None:
    """/laws の検索結果から、名前が完全に一致する現行の法律の law_id を選ぶ。"""
    for law in data.get("laws", []) or []:
        info = law.get("law_info", {}) or {}
        rev = law.get("revision_info", {}) or law.get("current_revision_info", {}) or {}
        title = rev.get("law_title") or info.get("law_title") or ""
        if title == name and info.get("law_id"):
            return info["law_id"]
    return None


def parse_revisions(data: dict) -> list[dict]:
    """/law_revisions の応答を、改正ごとの dict のリストにする。"""
    out = []
    for r in data.get("revisions", []) or []:
        out.append({
            "amend_id": r.get("amendment_law_id") or "",
            "amend_title": (r.get("amendment_law_title") or "").strip(),
            "amend_num": (r.get("amendment_law_num") or "").strip(),
            "promulgate": _parse_date(r.get("amendment_promulgate_date")),
            "enforce": _parse_date(r.get("amendment_enforcement_date")),
            "enforce_comment": (r.get("amendment_enforcement_comment") or "").strip(),
            "status": r.get("current_revision_status") or "",
        })
    return out


def is_relevant(rev: dict, law_name: str, today: date) -> bool:
    """まだ施行されていない、その法律そのものの改正か。"""
    if not rev["amend_title"] or law_name not in rev["amend_title"]:
        return False
    if rev["enforce"] is not None:
        return rev["enforce"] > today
    # 施行日が決まっていない（「政令で定める日」など）：未施行の印があるものだけ
    return rev["status"] in ("UnEnforced", "未施行") or bool(rev["enforce_comment"])


# ---------------------------------------------------------------- 記録と通知
def record(store: dict, law: WatchLaw, law_id: str, revs: list[dict], today: date, baseline: bool) -> None:
    """見つかった改正を store に足す（初回に見つかったものは「決まった」通知の対象にしない）。"""
    acts = store.setdefault("acts", {})
    for rev in revs:
        if not is_relevant(rev, law.name, today):
            continue
        key = rev["amend_id"] or f"{rev['amend_title']}|{rev['amend_num']}"
        act = acts.get(key)
        if act is None:
            act = {
                "title": rev["amend_title"],
                "num": rev["amend_num"],
                "promulgate": rev["promulgate"].isoformat() if rev["promulgate"] else None,
                "dates": [],
                "comment": "",
                "laws": [],
                "theme": law.theme,
                "weight": law.weight,
                "url": LAW_PAGE.format(law_id=rev["amend_id"]) if rev["amend_id"] else LAW_PAGE.format(law_id=law_id),
                "first_seen": today.isoformat(),
                "notified": [] if not baseline else ["decided"],
            }
            acts[key] = act
        if law.name not in act["laws"]:
            act["laws"].append(law.name)
        if rev["enforce"] and rev["enforce"].isoformat() not in act["dates"]:
            act["dates"].append(rev["enforce"].isoformat())
            act["dates"].sort()
        if not rev["enforce"] and rev["enforce_comment"] and not act["comment"]:
            act["comment"] = rev["enforce_comment"]
        # 重みは見張っている法律のうち一番高いもの
        if "高中低".index(law.weight) < "高中低".index(act["weight"]):
            act["weight"], act["theme"] = law.weight, law.theme


def new_decided(store: dict) -> list[dict]:
    """まだ知らせていない「改正が決まりました」の通知を返す（全部の法律を調べ終えてから呼ぶ）。"""
    events = []
    for act in store.get("acts", {}).values():
        if "decided" not in act["notified"]:
            act["notified"].append("decided")
            events.append(_event(act, "decided"))
    return events


def due_reminders(store: dict, today: date, remind_days=(90, 30)) -> list[dict]:
    """施行日が近づいた改正の通知。同じ法律・同じ施行日の改正は1件にまとめる（段階施行で
    何年か前の改正法の規定が同じ日に施行されるときに、何件も並ばないように）。"""
    days_sorted = sorted(remind_days, reverse=True)          # [90, 30]
    groups: dict[tuple, dict] = {}
    for key, act in store.get("acts", {}).items():
        for ds in act.get("dates", []):
            left = (date.fromisoformat(ds) - today).days
            if left < 0:
                continue
            due = [d for d in days_sorted if left <= d]
            if not due:
                continue
            tag = f"d{due[-1]}:{ds}"
            if tag in act["notified"]:
                continue
            act["notified"].append(tag)
            g = groups.setdefault((tuple(act["laws"]), ds, due[-1]), {"acts": [], "left": left})
            g["acts"].append(act)
    events = []
    for (law_names, ds, d), g in groups.items():
        acts = sorted(g["acts"], key=lambda a: a.get("promulgate") or "", reverse=True)   # 新しい改正法が先
        main = acts[0]
        title = f"【{_LABEL[f'd{d}']}】{'・'.join(law_names)}（{ds}施行）― {main['title']}"
        if main.get("num"):
            title += f"（{main['num']}）"
        if len(acts) > 1:
            title += f" ほか{len(acts) - 1}件"
        top = min(acts, key=lambda a: "高中低".index(a["weight"]))
        events.append({"title": title, "url": main["url"], "law_event": f"d{d}", "theme": top["theme"],
                       "weight": top["weight"], "days_left": g["left"]})
    return events


_LABEL = {"decided": "改正が決まりました", "d90": "施行まで約3か月", "d30": "施行まで約1か月"}


def _when(act: dict, ds: str | None = None) -> str:
    if ds:
        return ds
    if act.get("dates"):
        s = act["dates"][0]
        return s + ("ほか" if len(act["dates"]) > 1 else "")
    return "政令で定める日" if act.get("comment") else "未定"


def _event(act: dict, tag: str, ds: str | None = None, left: int | None = None) -> dict:
    title = f"【{_LABEL[tag]}】{act['title']}"
    if act.get("num"):
        title += f"（{act['num']}）"
    title += f" ― 施行：{_when(act, ds)}／対象：{'・'.join(act['laws'])}"
    return {"title": title, "url": act["url"], "law_event": tag, "theme": act["theme"],
            "weight": act["weight"], "days_left": left}


def upgrade_store(store: dict) -> dict:
    """古い形式の記録（Version 1 の更新法令一覧から作ったもの）は捨てる。"""
    if store.get("version") != STORE_VERSION:
        return {"version": STORE_VERSION, "acts": {}, "law_ids": {}}
    return store
