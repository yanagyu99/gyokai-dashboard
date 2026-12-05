// 業界ダッシュボードの画面。data/ の JSON を読んで表示する。
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const getJSON = (path, fallback) =>
    fetch(path + "?t=" + Date.now()).then((r) => (r.ok ? r.json() : fallback)).catch(() => fallback);

  // 前回見た時刻（ブラウザに保存。使えないときは1週間前とみなす）
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 保存できない環境 */ } },
  };
  const todayStr = new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);   // 日本時間の今日
  const daysAgo = (n) => new Date(Date.now() + 9 * 3600e3 - n * 86400e3).toISOString().slice(0, 10);
  let lastVisit = null;
  try { lastVisit = sessionStorage.getItem("prevVisit"); } catch (e) { /* なし */ }
  if (!lastVisit) {
    lastVisit = store.get("lastVisit") || daysAgo(7);
    try { sessionStorage.setItem("prevVisit", lastVisit); } catch (e) { /* なし */ }
  }
  store.set("lastVisit", todayStr);

  const LAW_LABEL = { decided: "改正決定", d90: "施行3か月前", d30: "施行1か月前" };

  function link(it) {
    const a = el("a", "title", it.title);
    a.href = it.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function itemRow(it, opts = {}) {
    const li = el("li", "item");
    li.appendChild(link(it));
    const info = el("div", "info");
    if (it.important) info.appendChild(el("span", "badge imp", "重要"));
    if (!it.baseline && it.first_seen > lastVisit) info.appendChild(el("span", "badge new", "新着"));
    if (it.law_event) info.appendChild(el("span", "badge law", LAW_LABEL[it.law_event] || it.law_event));
    if (!opts.hideSource) info.appendChild(el("span", null, it.source_name));
    info.appendChild(el("span", null, it.date || it.first_seen));
    (it.labels || []).slice(0, 3).forEach((l) => info.appendChild(el("span", "badge", l)));
    li.appendChild(info);
    return li;
  }

  // ---------------------------------------------------------------- 今週のピックアップ
  function renderWeekly(weekly, byId) {
    const list = $("weekly-list");
    if (!weekly || !weekly.picks || !weekly.picks.length) {
      $("weekly-tag").style.display = "none";
      list.replaceWith(el("p", "empty", "まだ選別されていません（毎週金曜の朝に更新）。"));
      return;
    }
    const isAI = weekly.method === "ai";
    const tag = $("weekly-tag");
    tag.textContent = isAI ? "AI要約" : "キーワード順";
    if (isAI) tag.classList.add("ai");
    $("weekly-range").textContent = `${weekly.week_start}〜${weekly.week_end}（${weekly.generated_at} 更新）`;
    $("weekly-overview").textContent = weekly.overview || "";
    weekly.picks.forEach((p) => {
      const it = byId[p.id];
      if (!it) return;
      const li = el("li");
      li.appendChild(link(it));
      const reason = el("span", "reason", [p.reason, it.source_name, it.date || it.first_seen].filter(Boolean).join(" ｜ "));
      li.appendChild(reason);
      list.appendChild(li);
    });
  }

  // ---------------------------------------------------------------- 法令
  function renderLaws(items, laws) {
    const since = daysAgo(60);
    const events = items
      .filter((it) => (it.source === "laws" || it.law_news) && it.first_seen >= since && !it.baseline)
      .sort((a, b) => b.first_seen.localeCompare(a.first_seen));
    const ul = $("law-events");
    if (!events.length) ul.replaceWith(el("p", "empty", "この60日間に、見張っている法令の動きはありません。"));
    else events.forEach((it) => ul.appendChild(itemRow(it, { hideSource: it.source === "laws" })));

    // 施行予定の一覧（同じ法律・同じ施行日は1行にまとめる。まだ施行されていない改正）
    const groups = {};
    Object.values((laws && laws.acts) || {}).forEach((a) => {
      Object.entries(a.dates || {}).forEach(([d, slot]) => {
        if (d !== "未定" && d < todayStr) return;
        Object.entries(slot.urls || {}).forEach(([law, url]) => {
          const g = (groups[law + "|" + d] = groups[law + "|" + d] || { law, d, acts: [], provisional: false, comment: "" });
          g.acts.push({ a, url });
          if (slot.provisional) { g.provisional = true; g.comment = g.comment || slot.comment; }
        });
      });
    });
    const rows = Object.values(groups).sort((x, y) =>
      (x.d === "未定" ? "9999" : x.d).localeCompare(y.d === "未定" ? "9999" : y.d) || x.law.localeCompare(y.law));
    const tb = $("law-upcoming");
    if (!rows.length) { $("law-upcoming-box").style.display = "none"; return; }
    rows.forEach((g) => {
      g.acts.sort((p, q) => (q.a.promulgate || "").localeCompare(p.a.promulgate || ""));   // 新しい改正法が先
      const tr = el("tr");
      const tdDate = el("td", null, g.d);
      if (g.provisional) tdDate.appendChild(el("div", "sub", "予定"));
      tr.appendChild(tdDate);
      const td = el("td");
      const link_ = el("a", null, g.law);
      link_.href = g.acts[0].url; link_.target = "_blank"; link_.rel = "noopener noreferrer";
      td.appendChild(link_);
      const main = g.acts[0].a;
      td.appendChild(el("div", "sub", main.title + (main.num ? `（${main.num}）` : "") + (g.acts.length > 1 ? ` ほか${g.acts.length - 1}件` : "")));
      if (g.provisional && g.comment) td.appendChild(el("div", "sub", "施行日：" + g.comment));
      tr.appendChild(td);
      tr.appendChild(el("td", null, g.d !== "未定" ? `${Math.round((Date.parse(g.d) - Date.parse(todayStr)) / 86400e3)}日` : ""));
      tb.appendChild(tr);
    });
  }

  // ---------------------------------------------------------------- 今週号の見出し
  function renderIssue(items) {
    const issue = items.filter((it) => it.kind === "issue").sort((a, b) => (b.date || "").localeCompare(a.date || ""))[0];
    if (!issue) { $("issue").style.display = "none"; return; }
    const t = $("issue-title");
    t.appendChild(link(issue));
    $("issue-body").textContent = issue.summary || "（見出しの本文は取得できませんでした。リンク先でご覧ください）";
  }

  // ---------------------------------------------------------------- 記事一覧
  function renderNews(items) {
    const news = items.filter((it) => it.kind !== "issue" && it.source !== "laws");
    const groups = [...new Set(news.map((it) => it.group).filter(Boolean))];
    const labels = [...new Set(news.flatMap((it) => it.labels || []))].sort();
    groups.forEach((g) => $("f-group").appendChild(new Option(g, g)));
    labels.forEach((l) => $("f-label").appendChild(new Option(l, l)));

    const saved = (k, d) => store.get("f-" + k) ?? d;
    $("f-period").value = saved("period", "since");
    $("f-important").checked = saved("important", "0") === "1";

    function draw() {
      const period = $("f-period").value, group = $("f-group").value, label = $("f-label").value;
      const imp = $("f-important").checked, q = $("f-q").value.trim();
      store.set("f-period", period); store.set("f-important", imp ? "1" : "0");
      const since = period === "since" ? lastVisit : period === "all" ? "0000" : daysAgo(Number(period));
      const rows = news.filter((it) =>
        (period === "all" || (it.first_seen > since && (period !== "since" || !it.baseline))) &&
        (!group || it.group === group) &&
        (!label || (it.labels || []).includes(label)) &&
        (!imp || it.important) &&
        (!q || it.title.includes(q)));
      rows.sort((a, b) => (b.important - a.important) || (b.date || b.first_seen).localeCompare(a.date || a.first_seen));

      const box = $("news-list");
      box.textContent = "";
      $("news-count").textContent = `${rows.length}件`;
      if (!rows.length) {
        box.appendChild(el("p", "empty", period === "since" ? "前回見てから増えた記事はありません。期間を広げると過去の記事も見られます。" : "条件に合う記事はありません。"));
        return;
      }
      // 重要な記事は上にまとめて、残りはソースごとにたたむ
      const important = rows.filter((it) => it.important);
      if (important.length) {
        const ul = el("ul", "list");
        important.forEach((it) => ul.appendChild(itemRow(it)));
        box.appendChild(ul);
      }
      const rest = rows.filter((it) => !it.important);
      const bySource = {};
      rest.forEach((it) => (bySource[it.source_name] = bySource[it.source_name] || []).push(it));
      Object.keys(bySource).forEach((name) => {
        const d = el("details", "group");
        const s = el("summary");
        s.appendChild(document.createTextNode(name + " "));
        s.appendChild(el("span", "n", `${bySource[name].length}件`));
        d.appendChild(s);
        const ul = el("ul", "list");
        bySource[name].forEach((it) => ul.appendChild(itemRow(it, { hideSource: true })));
        d.appendChild(ul);
        box.appendChild(d);
      });
    }
    ["f-period", "f-group", "f-label", "f-important"].forEach((id) => $(id).addEventListener("change", draw));
    $("f-q").addEventListener("input", draw);
    draw();
  }

  // ---------------------------------------------------------------- 収集の状況
  function renderStatus(runlog) {
    const ul = $("status");
    if (!runlog || !runlog.sources) { ul.appendChild(el("li", null, "まだ収集の記録がありません。")); return; }
    Object.values(runlog.sources).forEach((s) => {
      const bad = s.error || s.found === 0;
      const li = el("li", bad ? "err" : null,
        `${s.name}：${s.error ? "取得できませんでした" : s.found === 0 ? "記事が見つかりませんでした" : `取得${s.found}件・新規${s.new}件`}`);
      ul.appendChild(li);
    });
    if (runlog.laws) {
      const l = runlog.laws;
      ul.appendChild(el("li", l.errors && l.errors.length && l.method === "取得できず" ? "err" : null,
        `法令の改正（e-Gov）：更新${l.rows}件・通知${l.events}件`));
    }
  }

  Promise.all([
    getJSON("data/items.json", []),
    getJSON("data/weekly.json", null),
    getJSON("data/laws.json", {}),
    getJSON("data/runlog.json", null),
  ]).then(([items, weekly, laws, runlog]) => {
    const byId = Object.fromEntries(items.map((it) => [it.id, it]));
    $("meta").textContent = runlog ? `最終収集：${runlog.run_at}　｜　前回見た日：${lastVisit}` : "まだ収集されていません";
    renderWeekly(weekly, byId);
    renderLaws(items, laws);
    renderIssue(items);
    renderNews(items);
    renderStatus(runlog);
  });
})();
