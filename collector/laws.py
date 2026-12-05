"""法令の改正を見張る（e-Gov 法令API Version 2）。

見張る法律（config/laws.csv）ごとに、まだ施行されていない改正（公布済み＝成立して決まったもの）を調べる。
  - 改正法の名前に、見張っている法律の名前が入っているものだけを残す
    （例：「労働基準法の一部を改正する法律」は残す。ほかの法律の改正にともなう形式的な書き換えは外す）
  - 同じ改正法は1件にまとめて「改正が決まりました」を1回だけ出す
  - 施行の約3か月前・約1か月前の通知は、同じ法律・同じ施行日のものを1件にまとめる
  - 「政令で定める日」など施行日がまだ確定していない改正は、e-Gov が入れている期限いっぱいの日付を
    「予定」として扱い、画面と通知でそう分かるようにする

リンク先は、その改正が反映された法律の条文ページ
（https://laws.e-gov.go.jp/law/<法令ID>/<施行日>_<改正法ID>）。改正法そのもののページは e-Gov にない。
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

STORE_VERSION = 4
SITE = "https://laws.e-gov.go.jp/law/"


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
    m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", str(v or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def revision_url(law_revision_id: str | None, law_id: str) -> str:
    """改正が反映された条文ページのURL。改正の識別子がなければ、その法律の現行のページ。"""
    if law_revision_id and law_revision_id.count("_") >= 2:
        lid, rest = law_revision_id.split("_", 1)
        return SITE + lid + "/" + rest
    return SITE + law_id


# ---------------------------------------------------------------- APIの応答を読む
def pick_law_id(data: dict, name: str) -> str | None:
    """/laws の検索結果から、名前が完全に一致する法律の law_id を選ぶ。"""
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
        comment = (r.get("amendment_enforcement_comment") or "").strip()
        out.append({
            "rev_id": r.get("law_revision_id") or "",
            "amend_id": r.get("amendment_law_id") or "",
            "amend_title": (r.get("amendment_law_title") or "").strip(),
            "amend_num": (r.get("amendment_law_num") or "").strip(),
            "promulgate": _parse_date(r.get("amendment_promulgate_date")),
            "enforce": _parse_date(r.get("amendment_enforcement_date") or r.get("amendment_scheduled_enforcement_date")),
            # 施行日に説明文（「政令で定める日」など）が付いているものは、日付が確定していない
            "provisional": bool(comment),
            "comment": comment,
            "status": r.get("current_revision_status") or "",
        })
    return out


def is_relevant(rev: dict, law_name: str, today: date) -> bool:
    """まだ施行されていない、その法律そのものの改正か。"""
    if not rev["amend_title"] or law_name not in rev["amend_title"]:
        return False
    if rev["status"] in ("CurrentEnforced", "PreviousEnforced"):
        return False
    return rev["enforce"] is None or rev["enforce"] > today


# ---------------------------------------------------------------- 記録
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
                "laws": [],
                "dates": {},          # 施行日 → {"provisional": 予定か, "comment": 説明, "urls": {法律名: URL}}
                "theme": law.theme,
                "weight": law.weight,
                "first_seen": today.isoformat(),
                "notified": ["decided"] if baseline else [],
            }
            acts[key] = act
        if law.name not in act["laws"]:
            act["laws"].append(law.name)
        ds = rev["enforce"].isoformat() if rev["enforce"] else "未定"
        slot = act["dates"].setdefault(ds, {"provisional": rev["provisional"], "comment": rev["comment"], "urls": {}})
        slot["urls"][law.name] = revision_url(rev["rev_id"], law_id)
        if "高中低".index(law.weight) < "高中低".index(act["weight"]):
            act["weight"], act["theme"] = law.weight, law.theme


def _future_dates(act: dict) -> list[str]:
    return sorted(d for d in act.get("dates", {}) if d != "未定")


def _first_url(act: dict, ds: str | None = None) -> str:
    dates = act.get("dates", {})
    if ds is None:
        keys = _future_dates(act) or list(dates)
        ds = keys[0] if keys else None
    slot = dates.get(ds) if ds else None
    if slot and slot["urls"]:
        return next(iter(slot["urls"].values()))
    return "https://laws.e-gov.go.jp/"


def _when(act: dict, ds: str | None = None) -> str:
    def fmt(d):
        slot = act["dates"].get(d, {})
        return f"{d}（予定）" if slot.get("provisional") else d
    if ds:
        return fmt(ds)
    fut = _future_dates(act)
    if fut:
        return fmt(fut[0]) + ("ほか" if len(act["dates"]) > 1 else "")
    return "未定"


_LABEL = {"decided": "改正が決まりました", "d90": "施行まで約3か月", "d30": "施行まで約1か月"}


def new_decided(store: dict) -> list[dict]:
    """まだ知らせていない「改正が決まりました」の通知（全部の法律を調べ終えてから呼ぶ）。"""
    events = []
    for act in store.get("acts", {}).values():
        if "decided" in act["notified"]:
            continue
        act["notified"].append("decided")
        title = f"【{_LABEL['decided']}】{act['title']}"
        if act.get("num"):
            title += f"（{act['num']}）"
        title += f" ― 施行：{_when(act)}／対象：{'・'.join(act['laws'])}"
        events.append({"title": title, "url": _first_url(act), "law_event": "decided",
                       "theme": act["theme"], "weight": act["weight"], "days_left": None})
    return events


def due_reminders(store: dict, today: date, remind_days=(90, 30)) -> list[dict]:
    """施行日が近づいた改正の通知。同じ法律・同じ施行日のものは1件にまとめる
    （段階施行で、何年か前の改正法の規定が同じ日に施行されるときに何件も並ばないように）。"""
    days_sorted = sorted(remind_days, reverse=True)          # [90, 30]
    groups: dict[tuple, dict] = {}
    for act in store.get("acts", {}).values():
        for ds in _future_dates(act):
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
            for law_name, url in act["dates"][ds]["urls"].items():
                g = groups.setdefault((law_name, ds, due[-1]), {"acts": [], "left": left, "urls": {}})
                g["acts"].append(act)
                g["urls"][id(act)] = url
    events = []
    for (law_name, ds, d), g in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        acts = sorted(g["acts"], key=lambda a: a.get("promulgate") or "", reverse=True)   # 新しい改正法が先
        main = acts[0]
        provisional = any(a["dates"][ds].get("provisional") for a in acts)
        title = f"【{_LABEL[f'd{d}']}】{law_name}（{ds}施行{'予定' if provisional else ''}）― {main['title']}"
        if main.get("num"):
            title += f"（{main['num']}）"
        if len(acts) > 1:
            title += f" ほか{len(acts) - 1}件"
        top = min(acts, key=lambda a: "高中低".index(a["weight"]))
        events.append({"title": title, "url": g["urls"][id(main)], "law_event": f"d{d}",
                       "theme": top["theme"], "weight": top["weight"], "days_left": g["left"]})
    return events


def upgrade_store(store: dict) -> dict:
    """形式の古い記録は捨てて作り直す（リンクの形などを変えたとき）。"""
    if store.get("version") != STORE_VERSION:
        return {"version": STORE_VERSION, "acts": {}, "law_ids": dict(store.get("law_ids", {}))}
    return store
