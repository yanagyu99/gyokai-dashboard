"""見本のHTML・RSS・XMLで、拾い方と点数付けを確かめる。実サイトには接続しない。"""
from datetime import date
from pathlib import Path

from collector import extract, laws
from collector.dates import find_date
from collector.score import is_excluded, load_rules, score_text

CONFIG = Path(__file__).resolve().parent.parent / "config"
RULES = load_rules(CONFIG)


# ---------------------------------------------------------------- 日付
def test_dates():
    assert find_date("2026.11.17 公開") == date(2026, 11, 17)
    assert find_date("令和8年7月1日 令和8年度(第76回)税理士試験") == date(2026, 7, 1)
    assert find_date("令和元年5月1日") == date(2019, 5, 1)
    assert find_date("２０２６年１１月２７日") == date(2026, 11, 27)
    assert find_date("2026/11/19") == date(2026, 11, 19)
    # 公開日が先、見出し中の開催日が後 → 先に出てきた方
    assert find_date("2026.11.17 公開 「2026年12月15日 林 和弘氏」") == date(2026, 11, 17)
    assert find_date("令和8年度の試験") is None


# ---------------------------------------------------------------- HTML
LI_HTML = """
<html><body><nav><a href="/">トップ</a><a href="/about/">協会について</a></nav>
<ul class="list">
 <li><span>2026.11.17 公開</span><a href="/seminar/20261215/">2026年12月15日 林 和弘氏：出版はどこから来て、どこへ向かうのか</a></li>
 <li><span>2026.11.06 公開</span><a href="/seminar/20261202/">2026年12月2日 年忘れ、電子出版放談会 2026</a></li>
</ul>
<p><a href="/seminar/">一覧へ</a></p></body></html>"""


def test_li_with_dates():
    es = extract.parse_html(LI_HTML, "https://www.jepa.or.jp/seminar/")
    assert [e.date for e in es] == [date(2026, 11, 17), date(2026, 11, 6)]
    assert es[0].url == "https://www.jepa.or.jp/seminar/20261215/"
    assert es[0].title.startswith("2026年12月15日 林 和弘氏")


NTA_HTML = """
<ul><li>令和8年7月1日 <a href="/taxes/zeirishi/r08.pdf">令和8年度(第76回)税理士試験申込者数(PDF/53KB)</a></li>
<li>令和8年7月27日 <a href="/sake/hojo.htm">【酒類事業者向け】「酒類業振興支援事業費補助金」の募集の開始</a></li>
<li>令和8年6月30日 <a href="/nencho.htm">令和8年分年末調整のための各種様式</a></li></ul>"""


def test_japanese_era_list():
    es = extract.parse_html(NTA_HTML, "https://www.nta.go.jp/information/news/index.htm")
    assert len(es) == 3
    assert es[0].date == date(2026, 7, 1)


DL_HTML = """<dl class="news">
<dt>2026/11/19</dt><dd><a href="/exam/kenshu/teiki_annai.html">定期研修（第3期）の受講受付予定（大阪・東京・オンライン会場）</a></dd>
<dt>2026/07/16</dt><dd><a href="/exam/shiken/annai.html">国内旅行業務取扱管理者試験の受験案内（受付終了）</a></dd>
</dl>"""


def test_dt_dd_pairs():
    es = extract.parse_html(DL_HTML, "https://www.anta.or.jp/news/index.html")
    assert [e.date for e in es] == [date(2026, 11, 19), date(2026, 7, 16)]


TABLE_HTML = """<table>
<tr><td>2026.11.20</td><td>[技術検定]</td><td><a href="/x.pdf">令和８年度　２級管工事施工管理技術検定「第一次検定（後期）」 正答肢の訂正について</a></td></tr>
<tr><td>2026.11.16</td><td>[図書出版]</td><td><a href="/news/133848/">詳細</a> 監理技術者必携（令和８年版）販売終了について</td></tr>
</table>"""


def test_table_rows_and_generic_link_text():
    es = extract.parse_html(TABLE_HTML, "https://www.jctc.jp/news/")
    assert len(es) == 2
    # リンクの文字が「詳細」だけのときは、行の文字から日付を除いたものを見出しにする
    assert "監理技術者必携" in es[1].title and "2026" not in es[1].title


NODATE_HTML = """<header><a href="/">トップ</a><a href="/about/">書協について</a></header>
<div class="news"><ul>
<li><a href="/publication/contract.html#pdf1">出版契約書ヒナ型2026年版公開しました</a></li>
<li><a href="/zohon/zohon-winning.html">第59回造本装幀コンクールの受賞作品が発表されました。</a></li>
</ul></div>"""


def test_optional_dates_keep_long_links_only():
    es = extract.parse_html(NODATE_HTML, "https://www.jbpa.or.jp/", dates="optional", min_title_length=12)
    titles = [e.title for e in es]
    assert titles == ["出版契約書ヒナ型2026年版公開しました", "第59回造本装幀コンクールの受賞作品が発表されました。"]
    assert es[0].url == "https://www.jbpa.or.jp/publication/contract.html"   # #以降は外す


# ---------------------------------------------------------------- RSS
RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>書協が日販GHDに再質問状 米AI企業への書籍販売で</title><link>https://www.shinbunka.co.jp/archives/14913</link>
<pubDate>Thu, 26 Nov 2026 09:00:00 +0900</pubDate><description>&lt;p&gt;本文の冒頭&lt;/p&gt;</description></item>
<item><title>【人事】飛鳥新社、谷澤伸幸取締役が常務に</title><link>https://www.shinbunka.co.jp/archives/14910</link>
<pubDate>Thu, 26 Nov 2026 08:00:00 +0900</pubDate></item></channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>【イベント】著作権入門セミナー（オンライン）</title><link href="https://current.ndl.go.jp/car/1"/>
<updated>2026-11-27T10:00:00+09:00</updated></entry></feed>"""


def test_rss_and_atom():
    es = extract.parse_feed(RSS)
    assert es[0].date == date(2026, 11, 26) and es[0].summary == "本文の冒頭"
    a = extract.parse_feed(ATOM)
    assert a[0].url == "https://current.ndl.go.jp/car/1" and a[0].date == date(2026, 11, 27)
    assert extract.looks_like_feed(RSS) and extract.looks_like_feed(ATOM)


def test_feed_link_discovery():
    html = '<head><link rel="alternate" type="application/rss+xml" href="/feed/"></head><body><a href="/pcm/rss">RSS</a></body>'
    assert extract.find_feed_links(html, "https://example.jp/x/") == ["https://example.jp/feed/", "https://example.jp/pcm/rss"]


# ---------------------------------------------------------------- 点数・除外
SRC = {"id": "t", "name": "t", "base_score": 1}


def test_scoring():
    s, labels, m = score_text("2級・3級FP技能検定CBT試験 2026年度以降の変更点のご案内", RULES, SRC)
    assert m and s >= 3 and labels[0] in ("FP（2級・3級）", "試験制度の変更（全資格共通）")
    s, labels, m = score_text("書協が日販GHDに再質問状 米AI企業への書籍販売で", RULES, SRC)
    assert not m and s == 1          # 業界記事は base_score で残る
    s, labels, m = score_text("第三種電気主任技術者試験のＣＢＴ方式への移行について", RULES, SRC)
    assert m  # 「第三種電気主任技術者」
    # 英字の短い語は単語単位（SPIRIT には当てない）
    assert not score_text("SPIRIT of books", RULES, {"id": "x", "name": "x"})[2]
    assert score_text("SPI 2028年版", RULES, {"id": "x", "name": "x"})[2]


def test_source_keywords_and_bonus():
    src = {"id": "anta", "name": "anta", "require_match": True, "bonus": 1,
           "keywords": ["旅行業務取扱管理者試験: 高", "旅程管理: 低"]}
    s, labels, m = score_text("国内旅行業務取扱管理者試験の受験案内", RULES, src)
    assert m and s >= 4
    s, labels, m = score_text("試験の合格証書の送付について", RULES, src)
    assert not m


def test_exclusion():
    settings = {"exclude": ["【人事】", "人事異動"]}
    assert is_excluded("【人事】三省堂書店、新取締役に菊池晋氏", {}, settings)
    assert is_excluded("【酒類事業者向け】補助金", {"exclude": ["酒類"]}, settings)
    assert not is_excluded("書協が日販GHDに再質問状", {}, settings)


# ---------------------------------------------------------------- 法令（API v2）
import json as _json
REAL = _json.loads((Path(__file__).parent / "fixtures" / "egov_v2_sample.json").read_text(encoding="utf-8"))
LAWS_SEARCH = REAL["search"]          # e-Gov の実際の応答（2026-12-04 取得、必要な項目だけ）


def _watch():
    return {w.name: w for w in laws.load_watchlist(CONFIG)}


def _rev(aid, title, enforce=None, comment=None, status="UnEnforced", prom="2026-11-27", law_id="322AC0000000049"):
    return {"law_revision_id": f"{law_id}_{(enforce or '00000000').replace('-', '')}_{aid}",
            "amendment_law_id": aid, "amendment_law_title": title, "amendment_law_num": "令和八年法律第五十号",
            "amendment_promulgate_date": prom, "amendment_enforcement_date": enforce,
            "amendment_enforcement_comment": comment, "current_revision_status": status}


def _real_store(today=date(2026, 12, 4), baseline=True):
    w = _watch()
    store = laws.upgrade_store({})
    laws.record(store, w["所得税法"], "340AC0000000033",
                laws.parse_revisions(REAL["revisions"]["340AC0000000033"]), today, baseline)
    laws.record(store, w["労働安全衛生法"], "347AC0000000057",
                laws.parse_revisions(REAL["revisions"]["347AC0000000057"]), today, baseline)
    return store


def test_real_search_response():
    assert laws.pick_law_id(LAWS_SEARCH, "労働安全衛生法") == "347AC0000000057"
    assert laws.pick_law_id(LAWS_SEARCH, "民法") is None


def test_real_revisions_filtered():
    store = _real_store()
    titles = sorted({(a["title"], a["num"]) for a in store["acts"].values()})
    # 所得税法の改正法4本（令和5〜8年）と、労働安全衛生法の改正法1本だけが残る。
    # 年金・金商法・入管法などほかの法律の改正にともなう書き換え、施行済みのものは外れる
    assert titles == sorted([("所得税法等の一部を改正する法律", n) for n in
                             ("令和五年法律第三号", "令和六年法律第八号", "令和七年法律第十三号", "令和八年法律第十二号")]
                            + [("労働安全衛生法及び作業環境測定法の一部を改正する法律", "令和七年法律第三十三号")])
    r8 = store["acts"]["508AC0000000012"]
    assert sorted(r8["dates"]) == ["2027-01-01", "2027-07-22", "2028-01-01"]       # 2026-12-01 は施行済み
    assert r8["dates"]["2027-01-01"]["provisional"] is False
    assert r8["dates"]["2028-01-01"]["provisional"] is True                        # 「…翌年の一月一日」
    # リンクは改正が反映された所得税法の条文ページ（改正法単体のページは e-Gov にない）
    assert r8["dates"]["2027-01-01"]["urls"]["所得税法"] == "https://laws.e-gov.go.jp/law/340AC0000000033/20270101_508AC0000000012"
    assert laws.new_decided(store) == []                                           # 初回は通知しない


def test_real_reminders_grouped():
    store = _real_store()
    ev = laws.due_reminders(store, date(2026, 12, 4))
    titles = [e["title"] for e in ev]
    assert len(ev) == 2                                                            # 所得税法・労働安全衛生法の 2027-01-01
    shotoku = [e for e in ev if "】所得税法" in e["title"]][0]
    assert shotoku["title"].startswith("【施行まで約1か月】所得税法（2027-01-01施行）― 所得税法等の一部を改正する法律（令和八年法律第十二号） ほか3件")
    assert shotoku["url"] == "https://laws.e-gov.go.jp/law/340AC0000000033/20270101_508AC0000000012"
    anzen = [e for e in ev if "労働安全衛生法（" in e["title"]][0]
    assert anzen["url"] == "https://laws.e-gov.go.jp/law/347AC0000000057/20270101_507AC0000000033"
    assert all("laws.e-gov.go.jp/law/" in e["url"] and "/law/50" not in e["url"] for e in ev)   # 改正法単体のURLにしない
    assert laws.due_reminders(store, date(2026, 12, 5)) == []
    # 予定の日付（2027-07-22：政令で定める日に連動）は「予定」と付く
    later = laws.due_reminders(store, date(2027, 6, 1))
    assert any("2027-07-22施行予定" in e["title"] for e in later)


def test_new_act_decided_once():
    store = _real_store()
    w = _watch()
    laws.record(store, w["労働基準法"], "322AC0000000049", laws.parse_revisions({"revisions": [
        _rev("508AC0000000050", "労働基準法の一部を改正する法律", "2027-04-01"),
        _rev("508AC0000000050", "労働基準法の一部を改正する法律", "2028-04-01"),
    ]}), date(2026, 12, 4), baseline=False)
    ev = laws.new_decided(store)
    assert len(ev) == 1 and "労働基準法の一部を改正する法律" in ev[0]["title"] and "2027-04-01ほか" in ev[0]["title"]
    assert ev[0]["url"] == "https://laws.e-gov.go.jp/law/322AC0000000049/20270401_508AC0000000050"
    assert laws.new_decided(store) == []


def test_upgrade_keeps_law_ids():
    st = laws.upgrade_store({"version": 3, "acts": {"x": {}}, "law_ids": {"所得税法": "340AC0000000033"}})
    assert st == {"version": 4, "acts": {}, "law_ids": {"所得税法": "340AC0000000033"}}


def test_law_news_marking():
    from collector.main import is_law_news
    names = [w.name for w in laws.load_watchlist(CONFIG)]
    assert is_law_news("改正労働基準法が成立、2027年4月施行", names)
    assert is_law_news("所得税法等の一部を改正する法律（法律第十二号）", names)
    assert not is_law_news("所得税法施行令の一部を改正する政令（政令第三号）", names)
    assert not is_law_news("書協が日販GHDに再質問状", names)


# ---------------------------------------------------------------- 通しの動き（実サイトの代わりに見本を返す）
def test_main_end_to_end(tmp_path, monkeypatch):
    import collector.main as m
    pages = {
        "https://www.shinbunka.co.jp/cat/newsflash/feed": RSS,
        "https://www.jbpa.or.jp/": NODATE_HTML,
        "https://www.anta.or.jp/": DL_HTML,
    }

    def fake_get(self, url):
        if "/api/2/laws?" in url:
            return json.dumps(LAWS_SEARCH), url
        if "/api/2/law_revisions/" in url:
            lid = url.rsplit("/", 1)[1]
            return json.dumps(REAL["revisions"].get(lid, {"revisions": []})), url
        if url in pages:
            return pages[url], url
        raise m.requests.ConnectionError("offline")

    import json
    monkeypatch.setattr(m.Fetcher, "get", fake_get)
    monkeypatch.setattr(m, "DATA", tmp_path)
    assert m.main(["--today", "2026-11-27", "--only", "shinbunka,jbpa,anta,laws"]) == 0
    import json
    items = json.loads((tmp_path / "items.json").read_text(encoding="utf-8"))
    titles = [it["title"] for it in items]
    assert not any("【人事】" in t for t in titles)                       # 人事は除外
    assert any("再質問状" in t for t in titles)                            # 業界記事は残る
    assert any("国内旅行業務取扱管理者試験" in t for t in titles)
    assert not any("定期研修" in t for t in titles)                        # require_match で対象外
    assert all(it["baseline"] for it in items if it["source"] != "laws")   # 初回は新着扱いしない
    law_items = [it for it in items if it["source"] == "laws"]
    # 初回は「決まりました」は出さず、施行が近いものの通知だけ（2027-01-01 は残り35日 → 3か月前の枠）
    assert [it["law_event"] for it in law_items] == ["d90"]
    assert law_items[0]["url"] == "https://laws.e-gov.go.jp/law/347AC0000000057/20270101_507AC0000000033"
    store = json.loads((tmp_path / "laws.json").read_text(encoding="utf-8"))
    assert store["law_ids"]["労働安全衛生法"] == "347AC0000000057"
    assert list(store["acts"]) == ["507AC0000000033"]
    log = json.loads((tmp_path / "runlog.json").read_text(encoding="utf-8"))
    assert log["sources"]["shinbunka"]["how"].startswith("RSS")
    # 2日目：同じ内容なら新規0、新しい記事だけが baseline=False で足される
    pages["https://www.jbpa.or.jp/"] = NODATE_HTML.replace(
        "</ul>", '<li><a href="/new.html">出版契約書ヒナ型の新しい解説を公開しました</a></li></ul>')
    assert m.main(["--today", "2026-11-28", "--only", "shinbunka,jbpa,anta"]) == 0
    items2 = json.loads((tmp_path / "items.json").read_text(encoding="utf-8"))
    new = [it for it in items2 if it["first_seen"] == "2026-11-28"]
    assert [it["title"] for it in new] == ["出版契約書ヒナ型の新しい解説を公開しました"] and not new[0]["baseline"]


def test_title_cleanup_and_dedupe():
    html = """<ul>
<li><a href="/pr/1">2026.11.09 JEPA茶話会ゼミ連続講座 第3回「出版実務とアクセシビリティ」を開催</a></li>
<li><a href="/x/1">技術検定 令和８年度 ２級管工事施工管理技術検定 正答肢の訂正について</a> 2026.11.20</li>
<li><a href="/x/2">令和８年度 ２級管工事施工管理技術検定 正答肢の訂正について</a> 2026.11.20</li>
<li><a href="/s/1">2026年12月15日 林 和弘氏：出版はどこから来て、どこへ向かうのか ――電子出版40年とAIが変える知識創造の仕組み 17世紀、印刷技術と学術ジャーナルの成立は、科学者の知識共有を支え、近代科学の発展に重要な役割を果たした。</a></li>
</ul>"""
    es = extract.parse_html(html, "https://example.jp/")
    assert es[0].title.startswith("JEPA茶話会") and es[0].date == date(2026, 11, 9)
    assert len([e for e in es if "管工事" in e.title]) == 1          # ほぼ同じ見出しは1件に
    long = [e for e in es if "林 和弘" in e.title][0]
    assert len(long.title) <= 101 and long.title.endswith("…")


# ---------------------------------------------------------------- 週次選別
def _sample_items():
    base = {"source": "s", "source_name": "S", "group": "業界", "kind": "news", "url": "u", "date": None,
            "labels": [], "summary": "", "important": False}
    return [
        {**base, "id": "a", "title": "FP技能検定CBTの変更", "first_seen": "2026-12-03", "score": 4.5, "labels": ["FP（2級・3級）"], "baseline": False},
        {**base, "id": "b", "title": "書店の話題", "first_seen": "2026-12-02", "score": 1.0, "baseline": False},
        {**base, "id": "c", "title": "初回取得の記事", "first_seen": "2026-12-01", "score": 4.0, "baseline": True},
        {**base, "id": "d", "title": "古い記事", "first_seen": "2026-11-20", "score": 4.0, "baseline": False},
        {**base, "id": "e", "title": "ヘッドライン", "first_seen": "2026-12-03", "score": 2.0, "baseline": False, "kind": "issue"},
    ]


def test_curate_candidates_and_fallback():
    from collector import curate
    cands = curate.week_candidates(_sample_items(), date(2026, 12, 4))
    assert [c["id"] for c in cands] == ["a", "b"]          # 初回・古い・号の見出しは除く。点数順
    fb = curate.fallback(cands)
    assert fb["picks"][0] == {"id": "a", "reason": "FP（2級・3級）"}
    prompt = curate.build_prompt(cands)
    assert "id=a" in prompt and "FP技能検定CBTの変更" in prompt


def test_curate_parse_response():
    from collector import curate
    text = '```json\n{"overview": "試験制度の変更が目立つ週。", "picks": [{"id": "a", "reason": "CBTの変更点"}, {"id": "zzz", "reason": "架空"}, {"id": "a", "reason": "重複"}]}\n```'
    r = curate.parse_response(text, {"a", "b"})
    assert r["picks"] == [{"id": "a", "reason": "CBTの変更点"}]   # 候補にない id と重複は捨てる
    assert curate.parse_response("ごめんなさい", {"a"}) is None
    assert curate.parse_response('{"picks": []}', {"a"}) is None


def test_curate_main_without_key(tmp_path, monkeypatch):
    import json
    import collector.curate as c
    (tmp_path / "items.json").write_text(json.dumps(_sample_items(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(c, "DATA", tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert c.main(["--today", "2026-12-04"]) == 0
    w = json.loads((tmp_path / "weekly.json").read_text(encoding="utf-8"))
    assert w["method"] == "keywords" and w["picks"][0]["id"] == "a" and "APIキー" in w["note"]


def test_curate_main_with_ai(tmp_path, monkeypatch):
    import json
    import collector.curate as c
    (tmp_path / "items.json").write_text(json.dumps(_sample_items(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(c, "DATA", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")

    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"overview": "概要", "picks": [{"id": "b", "reason": "業界の動き"}, {"id": "a", "reason": "改訂の判断材料"}]}'}]}}]}

    monkeypatch.setattr(c.requests, "post", lambda *a, **k: R())
    assert c.main(["--today", "2026-12-04"]) == 0
    w = json.loads((tmp_path / "weekly.json").read_text(encoding="utf-8"))
    assert w["method"] == "ai" and [p["id"] for p in w["picks"]] == ["b", "a"]


def test_issue_body_and_feed_tail():
    assert extract.clean_summary("AIによる図書館の変化 […] The post 【本紙ヘッドライン】2026年11月26日号 first appeared on 新文化オンライン .") == "AIによる図書館の変化"
    html = """<html><body><header><a>メニュー</a></header><article><h1>【本紙ヘッドライン】2026年11月26日号</h1>
<div class="entry-content"><p>AIによる図書館の変化／「所蔵」から「利用」へ（1面）</p><p>トーハン　連結中間決算（2面）</p>
<p>The post 【本紙ヘッドライン】 first appeared on 新文化オンライン.</p></div></article><footer>著作権</footer></body></html>"""
    body = extract.article_text(html)
    assert body.split("\n") == ["AIによる図書館の変化／「所蔵」から「利用」へ（1面）", "トーハン 連結中間決算（2面）"]
