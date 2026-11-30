"""日付の読み取り。西暦（2026.11.27 / 2026/11/27 / 2026年11月27日）と和暦（令和8年11月27日）に対応。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

_ERA = {"令和": 2018, "平成": 1988}
_Z2H = str.maketrans("０１２３４５６７８９", "0123456789")

_WESTERN = re.compile(r"(20\d{2})\s*[./\-年]\s*(\d{1,2})\s*[./\-月]\s*(\d{1,2})\s*日?")
_JAPANESE = re.compile(r"(令和|平成)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_COMPACT = re.compile(r"\b(20\d{2})(\d{2})(\d{2})\b")


def today_jst() -> date:
    return datetime.now(JST).date()


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_date(text: str) -> date | None:
    """文字列の中で最初に見つかった日付を返す。見つからなければ None。"""
    if not text:
        return None
    t = text.translate(_Z2H)
    candidates: list[tuple[int, date]] = []
    m = _JAPANESE.search(t)
    if m:
        n = 1 if m.group(2) == "元" else int(m.group(2))
        dt = _safe(_ERA[m.group(1)] + n, int(m.group(3)), int(m.group(4)))
        if dt:
            candidates.append((m.start(), dt))
    m = _WESTERN.search(t)
    if m:
        dt = _safe(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            candidates.append((m.start(), dt))
    if not candidates:
        return None
    return min(candidates)[1]


def parse_compact(text: str | None) -> date | None:
    """yyyyMMdd 形式（e-Gov API）を読む。"""
    if not text:
        return None
    m = _COMPACT.search(text.strip())
    return _safe(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def strip_dates(text: str) -> str:
    t = _JAPANESE.sub(" ", text)
    t = _WESTERN.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip(" |・:：-　")
