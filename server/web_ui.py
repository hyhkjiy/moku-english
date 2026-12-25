#!/usr/bin/env python3
"""Self-contained warm-paper Web Review Book UI for Moku English."""
from __future__ import annotations


def render_index_html() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Moku English — 复习本</title>
<style>
  :root {
    --bg: #FAF6EE;
    --surface: #F2EBDF;
    --card: #FFFDF8;
    --border: #D8CEC0;
    --ink: #18191C;
    --muted: #6C6862;
    --flame: #E26236;
    --flame-soft: #F9E6DF;
    --sage: #369466;
    --sage-soft: #E1F2EA;
    --radius: 12px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.5;
  }
  .wrap { max-width: 960px; margin: 0 auto; padding: 24px 18px 64px; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding-bottom: 18px; border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .dot { width: 12px; height: 12px; border-radius: 999px; background: var(--flame); display: inline-block; }
  h1 { margin: 0; font-size: 22px; letter-spacing: -0.02em; }
  .subtitle { font-size: 13px; color: var(--muted); }
  nav { display: flex; gap: 8px; flex-wrap: wrap; }
  nav button {
    border: 1px solid var(--border); background: var(--card); color: var(--ink);
    padding: 8px 14px; border-radius: 999px; cursor: pointer; font-size: 14px; font-weight: 500;
  }
  nav button.active { background: var(--ink); color: #FFFDF9; border-color: var(--ink); }
  .panel { display: none; margin-top: 22px; }
  .panel.active { display: block; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 16px 18px;
  }
  .kpi-label { font-size: 12px; color: var(--muted); }
  .kpi-val { font-size: 28px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .kpi-val.flame { color: var(--flame); }
  .kpi-val.sage { color: var(--sage); }
  h2 { font-size: 16px; margin: 24px 0 10px; }
  .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 8px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600;
  }
  .btn.primary { background: var(--flame); color: #fff; border-color: var(--flame); }
  .btn.sage { background: var(--sage); color: #fff; border-color: var(--sage); }
  .btn.small { padding: 5px 10px; font-size: 12px; }
  input[type="text"], select {
    border: 1px solid var(--border); background: var(--card); color: var(--ink);
    padding: 9px 12px; border-radius: 8px; font-size: 14px;
  }
  input[type="text"] { flex: 1; min-width: 160px; }
  table { width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
  th, td { text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: top; }
  th { background: var(--surface); font-size: 12px; color: var(--muted); font-weight: 600; }
  tr:last-child td { border-bottom: none; }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600;
    background: var(--flame-soft); color: var(--flame);
  }
  .badge.ok { background: var(--sage-soft); color: var(--sage); }
  .badge.muted { background: var(--surface); color: var(--muted); }
  .topic-card {
    display: flex; justify-content: space-between; align-items: center; gap: 14px;
    background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 14px 16px; margin-bottom: 10px;
  }
  .topic-card.active { border-color: var(--flame); background: #FFF8F4; }
  .session-item { margin-bottom: 10px; }
  pre {
    background: #1E2024; color: #F5F2EB; padding: 14px; border-radius: 10px;
    overflow-x: auto; font-size: 12.5px; line-height: 1.5; margin: 10px 0 0;
  }
  .muted { color: var(--muted); font-size: 13px; }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: var(--ink); color: #fff;
    padding: 10px 16px; border-radius: 10px; font-size: 13px; opacity: 0; pointer-events: none;
    transition: opacity 0.2s;
  }
  .toast.show { opacity: 1; }
  .vault-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
  .vault-pill { background: var(--surface); border: 1px solid var(--border); padding: 4px 10px; border-radius: 999px; font-size: 12px; font-family: ui-monospace, monospace; }
  .form-card { margin-top: 12px; }
  .mission-banner { background: #FFF8F4; border: 1px solid var(--flame); }
  .err { color: #B23A36; font-size: 13px; margin-top: 8px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <span class="dot"></span>
      <div>
        <h1>Moku English</h1>
        <div class="subtitle">松果 CAM 液态宠物 · 静音闪卡与全双工英语复习本</div>
      </div>
    </div>
    <nav>
      <button class="active" data-tab="review">Today &amp; Review</button>
      <button data-tab="topics">Topics</button>
      <button data-tab="pairing">Device Pairing</button>
    </nav>
  </header>

  <section id="tab-review" class="panel active">
    <div class="kpis">
      <div class="card"><div class="kpi-label">魂火连胜</div><div class="kpi-val flame" id="kpi-streak">0</div></div>
      <div class="card"><div class="kpi-label">已完成对话</div><div class="kpi-val" id="kpi-sessions">0</div></div>
      <div class="card"><div class="kpi-label">待复习短语</div><div class="kpi-val flame" id="kpi-pending">0</div></div>
      <div class="card"><div class="kpi-label">已掌握短语</div><div class="kpi-val sage" id="kpi-mastered">0</div></div>
    </div>

    <div class="card form-card" style="margin-top:14px;">
      <div class="row" style="justify-content:space-between;">
        <strong style="font-size:14px;">Obsidian / Markdown 导出目录</strong>
        <button class="btn small" id="btn-refresh-review">刷新</button>
      </div>
      <div class="vault-list" id="vault-files"><span class="muted">暂无导出文件</span></div>
    </div>

    <h2>最近聊天生词与纠错本</h2>
    <div class="card form-card" style="margin-bottom:12px;">
      <form id="tip-form" class="row">
        <select id="tip-kind" aria-label="卡片类型">
          <option value="vocab">生词短语</option>
          <option value="stuck">卡壳表达</option>
          <option value="chinglish">中式纠错</option>
        </select>
        <input type="text" id="tip-native" placeholder="单词 / 短语 / 地道表达 (e.g. pick-me-up)" required>
        <input type="text" id="tip-reason" placeholder="简短中文解释 (e.g. 提神饮品)">
        <input type="text" id="tip-said" placeholder="聊天原句 / 原话（可选）">
        <button type="submit" class="btn primary">添加闪卡</button>
      </form>
    </div>
    <table>
      <thead>
        <tr>
          <th style="width:78px;">类型</th>
          <th style="width:24%;">单词 / 地道表达</th>
          <th style="width:26%;">中文解释</th>
          <th>聊天情境 / 原话</th>
          <th style="width:110px;">状态</th>
        </tr>
      </thead>
      <tbody id="tips-body"></tbody>
    </table>

    <h2>最近聊天归档（按日期保留，按需查询）</h2>
    <div class="card form-card" style="margin-bottom:12px;">
      <form id="chatlog-form" class="row">
        <input type="text" id="chatlog-q" placeholder="搜索最近聊天关键词（留空显示最近归档，如 coffee / decaf）">
        <button type="submit" class="btn">按需查询</button>
      </form>
    </div>
    <div id="chatlogs-list"><div class="card muted">暂无聊天归档记录。</div></div>

    <h2>历史会话复盘</h2>
    <div id="sessions-list"><div class="card muted">还没有会话记录，在板子上完成一次对话后会自动写入这里和 Obsidian vault。</div></div>
  </section>

  <section id="tab-topics" class="panel">
    <div class="card mission-banner">
      <div class="kpi-label">今日主线话题 (Today's Mission)</div>
      <div style="font-size:19px;font-weight:700;margin-top:4px;" id="active-topic-title">-</div>
      <div class="muted" id="active-topic-summary" style="margin-top:4px;"></div>
    </div>

    <div class="card form-card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px;">
        <strong style="font-size:14px;">添加自定义话题或拉取免费 HN 热门</strong>
        <button class="btn" id="btn-fetch-hn">刷新 HN 英文话题</button>
      </div>
      <form id="topic-form" class="row">
        <input type="text" id="topic-title" placeholder="输入英文话题标题..." required>
        <input type="text" id="topic-summary" placeholder="练习提示（可选）">
        <button type="submit" class="btn primary">设为今日话题</button>
      </form>
    </div>

    <h2>话题列表</h2>
    <div id="topics-list"></div>
  </section>

  <section id="tab-pairing" class="panel">
    <div class="card">
      <div class="kpi-label">可选鉴权 Token（仅当服务端设置了非默认 MOKU_AUTH_TOKEN 时填写）</div>
      <div class="row" style="margin-top:8px;">
        <input type="text" id="auth-token-input" placeholder="留空表示局域网免密模式">
        <button class="btn" id="btn-save-token">保存并重载</button>
      </div>
      <div class="err" id="auth-err"></div>
    </div>

    <h2>一键配对与烧录</h2>
    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <div>
          <div class="kpi-label">服务端地址</div>
          <div style="font-weight:700;font-family:ui-monospace,monospace;" id="pair-url">-</div>
        </div>
        <button class="btn primary" id="btn-copy-cmd">复制部署命令</button>
      </div>
      <pre id="pair-cmd">-</pre>
    </div>

    <h2>配对 JSON Payload</h2>
    <div class="card">
      <pre id="pair-json">-</pre>
    </div>

    <h2>板端快速测试命令（在板子 SSH 上执行）</h2>
    <div class="card">
      <pre>curl -sS -X POST http://127.0.0.1:18790/tools/set_moku_mood \\
  -H "Content-Type: application/json" \\
  -d '{"mood":"cheer","phrase":"Nailed it!"}'</pre>
    </div>
  </section>
</div>
<div class="toast" id="toast"></div>

<script>
const $ = (s) => document.querySelector(s);
const toast = (msg) => {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  setTimeout(() => el.classList.remove("show"), 2000);
};
const esc = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({
  "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
}[c]));

function authHeaders() {
  const tok = localStorage.getItem("moku_token") || "";
  const h = {"Content-Type": "application/json"};
  if (tok) h["X-Moku-Token"] = tok;
  return h;
}

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { ...authHeaders(), ...(opts.headers || {}) } });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) {
    $("#auth-err").textContent = "需要鉴权 Token，请在 Device Pairing 中填入正确的 MOKU_AUTH_TOKEN。";
  } else {
    $("#auth-err").textContent = "";
  }
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

async function loadReviews() {
  const data = await api("/api/reviews");
  $("#kpi-streak").textContent = data.streak_days;
  $("#kpi-sessions").textContent = data.sessions_count;
  $("#kpi-pending").textContent = data.pending_count;
  $("#kpi-mastered").textContent = data.mastered_count;

  const vf = data.vault_files || [];
  $("#vault-files").innerHTML = vf.length
    ? vf.map(f => `<span class="vault-pill">${esc(f)}</span>`).join("")
    : '<span class="muted">暂无导出文件</span>';

  const tips = data.tips || [];
  const kindMeta = (k) => {
    if (k === "vocab") return { label: "生词", cls: "" };
    if (k === "stuck") return { label: "卡壳", cls: "muted" };
    return { label: "纠错", cls: "muted" };
  };
  $("#tips-body").innerHTML = tips.map(t => {
    const km = kindMeta(t.kind || "chinglish");
    return `
    <tr>
      <td><span class="badge ${km.cls}">${km.label}</span></td>
      <td><strong>${esc(t.term || t.native_way)}</strong></td>
      <td>${esc(t.meaning_zh || t.reason)}</td>
      <td class="muted">${esc(t.context || t.user_said)}</td>
      <td>
        <button class="btn small ${t.mastered ? 'sage' : ''}" data-master="${esc(t.id)}" data-next="${t.mastered ? '0' : '1'}">
          ${t.mastered ? '已掌握' : '标记掌握'}
        </button>
      </td>
    </tr>
  `;
  }).join("");

  document.querySelectorAll("[data-master]").forEach(btn => {
    btn.onclick = async () => {
      await api(`/api/flashcards/${encodeURIComponent(btn.dataset.master)}/master`, {
        method: "POST",
        body: JSON.stringify({ mastered: btn.dataset.next === "1" })
      });
      toast(btn.dataset.next === "1" ? "已标记掌握" : "已恢复复习");
      loadReviews();
    };
  });

  const sessions = data.sessions || [];
  $("#sessions-list").innerHTML = sessions.length
    ? sessions.map(s => `
      <div class="card session-item">
        <div class="row" style="justify-content:space-between;">
          <div><span class="badge muted">${esc(s.mode)}</span> <strong style="margin-left:6px;">Session #${s.id}</strong></div>
          <span class="muted">${esc(s.created_at)} · 连胜 ${s.streak_days} 天</span>
        </div>
        <div style="margin-top:8px;">${esc(s.summary)}</div>
        ${s.llm_notes ? `<div class="muted" style="margin-top:8px;white-space:pre-wrap;border-top:1px solid var(--border);padding-top:8px;">${esc(s.llm_notes)}</div>` : ""}
      </div>
    `).join("")
    : '<div class="card muted">还没有会话记录，在板子上完成一次对话后会自动写入这里和 Obsidian vault。</div>';
}

async function loadTopics(refresh = false) {
  const data = await api(refresh ? "/api/topics?refresh=1" : "/api/topics");
  const list = data.topics || [];
  const active = list.find(t => t.active) || list[0];
  $("#active-topic-title").textContent = active ? active.title : "-";
  $("#active-topic-summary").textContent = active ? (active.summary || "") : "";

  $("#topics-list").innerHTML = list.map(t => `
    <div class="topic-card ${t.active ? 'active' : ''}">
      <div>
        <div>
          <span class="badge ${t.active ? 'ok' : 'muted'}">${t.active ? '今日主线' : esc(t.source)}</span>
          <strong style="margin-left:8px;">${esc(t.title)}</strong>
        </div>
        <div class="muted" style="margin-top:4px;">${esc(t.summary)} ${t.url ? `· <a href="${esc(t.url)}" target="_blank" rel="noopener">链接</a>` : ""}</div>
      </div>
      ${t.active ? '' : `<button class="btn small" data-activate="${t.id}">设为主线</button>`}
    </div>
  `).join("");

  document.querySelectorAll("[data-activate]").forEach(btn => {
    btn.onclick = async () => {
      await api("/api/topics", { method: "POST", body: JSON.stringify({ action: "activate", topic_id: Number(btn.dataset.activate) }) });
      toast("已切换今日话题");
      loadTopics(false);
    };
  });
}

async function loadPairing() {
  const data = await api("/api/pairing");
  $("#pair-url").textContent = data.server_url || "-";
  $("#pair-cmd").textContent = data.deploy_cmd || "-";
  $("#pair-json").textContent = JSON.stringify(data.payload || {}, null, 2);
}

async function loadChatLogs(q = "") {
  const qs = new URLSearchParams({ days: "14", limit: "8" });
  if (q.trim()) qs.set("q", q.trim());
  const data = await api("/api/chat_logs?" + qs.toString());
  const logs = data.logs || [];
  $("#chatlogs-list").innerHTML = logs.length
    ? logs.map(l => {
      const turns = (l.matched_turns && l.matched_turns.length ? l.matched_turns : (l.turns || [])).slice(-6);
      const turnsHtml = turns.map(t => `
        <div style="margin-top:4px;font-size:13px;">
          <span class="muted">[${esc(t.speaker || "moku")}]</span> ${esc(t.text)}
        </div>
      `).join("");
      return `
        <div class="card session-item">
          <div class="row" style="justify-content:space-between;">
            <div>
              <span class="badge muted">${esc(l.log_date)}</span>
              <span class="badge muted" style="margin-left:4px;">${esc(l.mode)}</span>
              <strong style="margin-left:6px;">${esc(l.topic || l.session_key)}</strong>
            </div>
            <span class="muted">${(l.turns || []).length} 句</span>
          </div>
          <div style="margin-top:6px;">${turnsHtml}</div>
        </div>
      `;
    }).join("")
    : '<div class="card muted">未找到匹配的聊天归档记录。</div>';
}

document.querySelectorAll("nav button").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll("nav button").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    $("#tab-" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "review") {
      loadReviews().catch(e => toast(e.message));
      loadChatLogs($("#chatlog-q").value || "").catch(() => {});
    }
    if (btn.dataset.tab === "topics") loadTopics(false).catch(e => toast(e.message));
    if (btn.dataset.tab === "pairing") loadPairing().catch(e => toast(e.message));
  };
});

$("#btn-refresh-review").onclick = () => {
  Promise.all([loadReviews(), loadChatLogs($("#chatlog-q").value || "")])
    .then(() => toast("已刷新"))
    .catch(e => toast(e.message));
};
$("#chatlog-form").onsubmit = (ev) => {
  ev.preventDefault();
  loadChatLogs($("#chatlog-q").value || "").then(() => toast("已更新聊天归档")).catch(e => toast(e.message));
};
$("#btn-fetch-hn").onclick = () => {
  toast("正在拉取 Hacker News...");
  loadTopics(true).then(() => toast("已更新 HN 话题")).catch(e => toast(e.message));
};
$("#tip-form").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const kind = $("#tip-kind").value;
    if (kind === "chinglish") {
      await api("/api/tips", {
        method: "POST",
        body: JSON.stringify({
          kind: "chinglish",
          user_said: $("#tip-said").value || "来自手动记录",
          native_way: $("#tip-native").value,
          reason: $("#tip-reason").value
        })
      });
    } else {
      await api("/api/vocab_cards", {
        method: "POST",
        body: JSON.stringify({
          kind,
          term: $("#tip-native").value,
          meaning_zh: $("#tip-reason").value || "待补充中文解释",
          context: $("#tip-said").value
        })
      });
    }
    $("#tip-said").value = ""; $("#tip-native").value = ""; $("#tip-reason").value = "";
    toast("已添加到闪卡和 Obsidian");
    loadReviews();
  } catch (e) { toast(e.message); }
};
$("#topic-form").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/topics", {
      method: "POST",
      body: JSON.stringify({
        title: $("#topic-title").value,
        summary: $("#topic-summary").value,
        activate: true
      })
    });
    $("#topic-title").value = ""; $("#topic-summary").value = "";
    toast("已设为今日主线话题");
    loadTopics(false);
  } catch (e) { toast(e.message); }
};
$("#btn-copy-cmd").onclick = () => {
  const txt = $("#pair-cmd").textContent;
  navigator.clipboard?.writeText(txt).then(() => toast("已复制部署命令")).catch(() => toast("请手动复制"));
};
$("#auth-token-input").value = localStorage.getItem("moku_token") || "";
$("#btn-save-token").onclick = () => {
  localStorage.setItem("moku_token", $("#auth-token-input").value.trim());
  toast("Token 已保存");
  loadReviews().catch(e => toast(e.message));
  loadPairing().catch(() => {});
};

loadReviews().catch(() => {});
loadChatLogs("").catch(() => {});
</script>
</body>
</html>
"""
