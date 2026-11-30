"""一覧ページから記事（タイトル・リンク・日付）を拾う。

サイトごとの細かい指定をしなくても動くように、次の考え方で拾う。
  1. RSS / Atom があればそれを使う
  2. なければ、ページ内のリンク1つずつについて、リンクを囲む行（li / tr / dl など）に
     日付が書かれているかを調べ、「日付＋リンク」の組を記事とみなす
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urldefrag

from bs4 import BeautifulSoup, Tag

from .dates import find_date, strip_dates

ROW_TAGS = ("li", "tr", "dd", "dt", "article", "p", "div", "section")
MAX_ROW_TEXT = 300
# 本文以外の決まり文句のリンク（これだけのリンクは拾わない）
GENERIC_LINK_TEXT = re.compile(
    r"^(詳細|詳しく|もっと見る|一覧|一覧へ|一覧はこちら|こちら|続きを読む|more|MORE|PDF|ダウンロード|"
    r"過去の記事はこちら|お知らせ一覧へ|トップ|ホーム|戻る|次へ|前へ|\d+)$"
)


@dataclass
class Entry:
    title: str
    url: str
    date: date | None = None
    summary: str = ""
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- RSS / Atom
def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed(xml_text: str | bytes, base_url: str = "") -> list[Entry]:
    try:
        root = ET.fromstring(xml_text if isinstance(xml_text, bytes) else xml_text.encode("utf-8"))
    except ET.ParseError:
        return []
    entries: list[Entry] = []
    for node in root.iter():
        name = _localname(node.tag)
        if name not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        link = ""
        for child in node:
            cname = _localname(child.tag)
            if cname == "link":
                link = child.get("href") or (child.text or "").strip() or link
            elif child.text:
                fields.setdefault(cname, child.text.strip())
        title = re.sub(r"\s+", " ", fields.get("title", "")).strip()
        if not title or not link:
            continue
        d = None
        for key in ("pubDate", "date", "published", "updated", "issued"):
            raw = fields.get(key)
            if not raw:
                continue
            try:
                d = parsedate_to_datetime(raw).date()
            except (TypeError, ValueError, IndexError):
                d = find_date(raw.replace("T", " "))
            if d:
                break
        body = fields.get("encoded") or fields.get("description") or fields.get("summary") or fields.get("content", "")
        summary = clean_summary(BeautifulSoup(body, "html.parser").get_text(" ", strip=True))
        entries.append(Entry(title=title, url=urljoin(base_url, link), date=d, summary=summary[:1500]))
    return entries


def looks_like_feed(text: str) -> bool:
    head = text.lstrip()[:500].lower()
    return head.startswith("<?xml") and ("<rss" in head or "<feed" in head or "<rdf" in head) or "<rss" in head


def find_feed_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    urls = []
    for link in soup.find_all("link", attrs={"rel": True, "type": True, "href": True}):
        if "alternate" in link.get("rel", []) and ("rss" in link["type"] or "atom" in link["type"]):
            urls.append(urljoin(base_url, link["href"]))
    for a in soup.find_all("a", href=True):
        if a.get_text(strip=True).upper() in ("RSS", "RSS配信", "RSSフィード"):
            urls.append(urljoin(base_url, a["href"]))
    # 重複を除いて順序を保つ（コメント欄のフィードは除外）
    seen, out = set(), []
    for u in urls:
        if u not in seen and "comments" not in u:
            seen.add(u)
            out.append(u)
    return out


# ---------------------------------------------------------------- HTML
def _row_of(a: Tag) -> Tag | None:
    """リンクを囲む「1行」を探す。長すぎる要素（ページ全体など）は行とみなさない。"""
    node = a.parent
    while isinstance(node, Tag) and node.name not in ("body", "html"):
        if node.name in ROW_TAGS:
            text = node.get_text(" ", strip=True)
            if len(text) <= MAX_ROW_TEXT:
                # dt と dd が組になっている一覧（dt に日付、dd に見出し）
                if node.name == "dd":
                    prev = node.find_previous_sibling("dt")
                    if prev is not None:
                        return _merge(prev, node)
                return node
            return None
        node = node.parent
    return None


class _Merged:
    def __init__(self, *nodes: Tag):
        self.nodes = nodes

    def get_text(self, sep=" ", strip=True):
        return sep.join(n.get_text(sep, strip=strip) for n in self.nodes)


def _merge(*nodes: Tag) -> _Merged:
    return _Merged(*nodes)


MAX_TITLE = 100
_LEADING_DATE = re.compile(r"^\s*(20\d{2}[./\-年]\s*\d{1,2}[./\-月]\s*\d{1,2}日?|(令和|平成)(元|\d{1,2})年\d{1,2}月\d{1,2}日)\s*")


def _clean_title(anchor_text: str, row_text: str, row_date: date | None = None) -> str:
    title = anchor_text
    if len(title) < 6 or GENERIC_LINK_TEXT.match(title):
        title = strip_dates(row_text)
    title = re.sub(r"\s+", " ", title).strip()
    title = re.sub(r"^(NEW|New|new|新着|更新)\s*", "", title)
    title = re.sub(r"\s*(NEW|New|new)$", "", title)
    # 先頭の日付が掲載日と同じなら（「2026.11.09 …」）日付欄と重なるので外す。
    # 開催日など掲載日と違う日付は、見出しの一部として残す
    m = _LEADING_DATE.match(title)
    if m and row_date is not None and find_date(m.group(0)) == row_date:
        title = title[m.end():]
    title = title.strip(" 　|")
    # 見出しに紹介文までつながっている場合（カード型の一覧）は長さで切る
    if len(title) > MAX_TITLE:
        title = title[:MAX_TITLE].rstrip() + "…"
    return title


def _is_duplicate(title: str, titles: list[str]) -> bool:
    """同じソース内で、ほぼ同じ見出し（片方がもう片方を含む）を重複とみなす。"""
    core = title.rstrip("…")
    for t in titles:
        other = t.rstrip("…")
        if core == other or (min(len(core), len(other)) >= 15 and (core in other or other in core)):
            return True
    return False


def parse_html(html: str, base_url: str, *, dates: str = "required", scope: str | None = None,
               min_title_length: int = 8, max_items: int = 50) -> list[Entry]:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    roots = soup.select(scope) if scope else [soup]
    if not roots:
        roots = [soup]
    entries: list[Entry] = []
    seen: set[str] = set()
    titles: list[str] = []
    for root in roots:
        for a in root.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            url = urldefrag(urljoin(base_url, href))[0]
            anchor_text = a.get_text(" ", strip=True)
            row = _row_of(a)
            row_text = row.get_text(" ", strip=True) if row is not None else anchor_text
            d = find_date(row_text) if row is not None else None
            if dates == "required" and d is None:
                continue
            title = _clean_title(anchor_text, row_text, d)
            if len(title) < min_title_length or GENERIC_LINK_TEXT.match(title):
                continue
            key = url + "|" + title
            if key in seen or _is_duplicate(title, titles):
                continue
            seen.add(key)
            titles.append(title)
            entries.append(Entry(title=title, url=url, date=d))
            if len(entries) >= max_items:
                return entries
    return entries


_FEED_TAIL = re.compile(r"(\[(…|&#8230;|\.\.\.)\])?\s*The post .*? first appeared on .*$", re.S)


def clean_summary(text: str) -> str:
    """RSSの抜粋の末尾に付く定型文（「The post … first appeared on …」）を外す。"""
    return _FEED_TAIL.sub("", text or "").strip()


def article_text(html: str, limit: int = 1500) -> str:
    """記事ページから本文を行ごとに取り出す（号ごとの見出し枠用）。"""
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form"]):
        t.decompose()
    node = None
    for sel in (".entry-content", ".post-content", ".article-body", "article", "main"):
        node = soup.select_one(sel)
        if node is not None:
            break
    if node is None:
        return ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in node.get_text("\n").split("\n")]
    lines = [ln for ln in lines if ln and not ln.startswith(("The post ", "シェア", "Tweet"))]
    return clean_summary("\n".join(lines))[:limit]


def find_follow_links(html: str, base_url: str, pattern: str, limit: int = 3) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    rx = re.compile(pattern)
    out: list[str] = []
    for a in soup.find_all("a", href=True):
        if rx.search(a.get_text(" ", strip=True)):
            u = urldefrag(urljoin(base_url, a["href"]))[0]
            if u not in out:
                out.append(u)
        if len(out) >= limit:
            break
    return out
