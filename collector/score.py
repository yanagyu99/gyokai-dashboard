"""重み表（資格別・テーマ別）による点数付け。

点数の考え方
  - 当たった項目の重みのうち一番高いもの（高=3, 中=2, 低=1）
  - 当たった項目が複数あれば 0.5 ずつ足す（最大 +1）
  - ソースの bonus（公式の告知など）を足す
  - どれにも当たらなければ、ソースの base_score
  - 3点以上を「重要」とする
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

WEIGHT = {"高": 3, "中": 2, "低": 1}
IMPORTANT_AT = 3.0


@dataclass(frozen=True)
class Rule:
    label: str        # 画面に出す名前（資格名・テーマ名）
    kind: str         # 資格 / テーマ / ソース
    weight: int
    keywords: tuple[str, ...]


def _split(s: str) -> list[str]:
    return [k.strip() for k in re.split(r"[,、，]", s or "") if k.strip()]


def _base_name(name: str) -> str:
    """「FP（2級・3級）」→「FP」のように、かっこ書きを外した名前。"""
    return re.sub(r"[（(].*?[）)]", "", name).strip()


def load_rules(config_dir: Path) -> list[Rule]:
    rules: list[Rule] = []
    with open(config_dir / "qualifications.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            kws = _split(row["検索キーワード"])
            base = _base_name(row["資格名"])
            # 短すぎる名前（例「漢検」は3文字なのでOK、「FP」は2文字なので語として使わない）
            if len(base) >= 3 and base not in kws:
                kws.append(base)
            rules.append(Rule(row["資格名"], "資格", WEIGHT.get(row["重み"].strip(), 1), tuple(kws)))
    with open(config_dir / "themes.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rules.append(Rule(row["テーマ"], "テーマ", WEIGHT.get(row["重み"].strip(), 1), tuple(_split(row["キーワード"]))))
    return rules


def source_rules(source: dict) -> list[Rule]:
    out = []
    for item in source.get("keywords", []) or []:
        word, _, w = str(item).partition(":")
        word, w = word.strip(), w.strip()
        if word:
            out.append(Rule(word, "ソース", WEIGHT.get(w, 1), (word,)))
    return out


def _matches(keyword: str, text: str) -> bool:
    # 英字だけの短い語（SPI, CBT など）は単語の区切りで判定する（"SPIRIT" に当てない）
    if re.fullmatch(r"[A-Za-z0-9&\. ]+", keyword):
        return re.search(r"(?<![A-Za-z])" + re.escape(keyword) + r"(?![A-Za-z])", text) is not None
    return keyword in text


def score_text(text: str, rules: list[Rule], source: dict) -> tuple[float, list[str], bool]:
    """(点数, 当たった資格・テーマ名, どれかに当たったか) を返す。"""
    hits: list[Rule] = []
    for r in rules + source_rules(source):
        if any(_matches(k, text) for k in r.keywords):
            if r.label not in [h.label for h in hits]:
                hits.append(r)
    if not hits:
        return float(source.get("base_score", 0)), [], False
    top = max(h.weight for h in hits)
    extra = min(0.5 * (len(hits) - 1), 1.0)
    score = top + extra + float(source.get("bonus", 0))
    # 画面に出すのは資格・テーマの名前（ソース独自の語は出さない）、重い順
    labels = [h.label for h in sorted(hits, key=lambda h: -h.weight) if h.kind != "ソース"]
    return score, labels, True


def is_excluded(title: str, source: dict, settings: dict) -> bool:
    words = list(settings.get("exclude", []) or []) + list(source.get("exclude", []) or [])
    return any(w in title for w in words)
