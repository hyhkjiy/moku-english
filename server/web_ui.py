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
    --charcoal: #2F3238;
    --flame: #E26236;
    --flame-soft: #F9E6DF;
    --sage: #369466;
    --sage-soft: #E1F2EA;
    --danger: #C24844;
    --danger-soft: #FBE9E8;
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
  .btn:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn.primary { background: var(--flame); color: #fff; border-color: var(--flame); }
  .btn.sage { background: var(--sage); color: #fff; border-color: var(--sage); }
  .btn.danger { background: var(--danger-soft); color: var(--danger); border-color: #E7B8B6; }
  .btn.small { padding: 5px 10px; font-size: 12px; }
  .btn.ghost { background: transparent; border-color: transparent; color: var(--muted); }
  .btn.ghost:hover { color: var(--ink); background: var(--surface); }
  input[type="text"], select {
    border: 1px solid var(--border); background: var(--card); color: var(--ink);
    padding: 9px 12px; border-radius: 8px; font-size: 14px;
  }
  input[type="text"] { flex: 1; min-width: 160px; }
  .filter-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; margin-bottom: 10px; }
  .chip-group { display: flex; gap: 6px; flex-wrap: wrap; }
  .chip {
    border: 1px solid var(--border); background: var(--card); color: var(--muted);
    padding: 4px 11px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
  }
  .chip.active { background: var(--charcoal); color: #FFFDF9; border-color: var(--charcoal); }
  table { width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
  th, td { text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: top; }
  th { background: var(--surface); font-size: 12px; color: var(--muted); font-weight: 600; }
  tr:last-child td { border-bottom: none; }
  .actions { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600;
    background: var(--flame-soft); color: var(--flame);
  }
  .badge.ok { background: var(--sage-soft); color: var(--sage); }
  .badge.flame { background: var(--flame-soft); color: var(--flame); }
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
    transition: opacity 0.2s; z-index: 60;
  }
  .toast.show { opacity: 1; }
  .vault-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
  .vault-pill {
    background: var(--surface); border: 1px solid var(--border); padding: 4px 10px;
    border-radius: 999px; font-size: 12px; font-family: ui-monospace, monospace;
    color: var(--ink); cursor: pointer;
  }
  .vault-pill:hover { border-color: var(--flame); color: var(--flame); }
  .form-card { margin-top: 12px; }
  .mission-banner { background: #FFF8F4; border: 1px solid var(--flame); }
  .err { color: var(--danger); font-size: 13px; margin-top: 8px; }
  details.debug-box { margin-top: 14px; background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 16px; }
  details.debug-box summary { cursor: pointer; font-size: 13px; font-weight: 600; color: var(--muted); }
  details.debug-box.session-metrics { margin-top: 10px; background: var(--surface); padding: 8px 12px; border-radius: 8px; }
  details.debug-box.session-metrics summary { font-size: 12px; }
  .metrics-grid { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-top: 8px; font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .metrics-grid strong { color: var(--ink); font-weight: 600; }
  .modal-backdrop {
    position: fixed; inset: 0; background: rgba(24, 25, 28, 0.42);
    display: none; align-items: center; justify-content: center; padding: 18px; z-index: 50;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    width: 100%; max-width: 680px; max-height: 82vh; overflow: auto;
    background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 18px 20px; box-shadow: 0 18px 48px rgba(24, 25, 28, 0.22);
  }
  .modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }
  .modal-body { margin-top: 14px; }
  .field { margin-bottom: 12px; }
  .field label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
  .field input[type="text"], .field select { width: 100%; }
  .md-preview {
    white-space: pre-wrap; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12.5px; line-height: 1.6; background: var(--surface); padding: 14px;
    border-radius: 8px; border: 1px solid var(--border); color: var(--ink);
  }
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
      <button class="active" data-tab="review">今日复盘</button>
      <button data-tab="topics">练习话题</button>
      <button data-tab="pairing">设备配对</button>
    </nav>
  </header>

  <section id="tab-review" class="panel active">
    <div class="kpis">
      <div class="card">
        <div class="kpi-label">魂火连胜</div>
        <div class="kpi-val flame" id="kpi-streak">0</div>
        <div class="muted" style="font-size:12px;margin-top:2px;" id="kpi-total-days">累计 0 天</div>
      </div>
      <div class="card"><div class="kpi-label">已完成对话</div><div class="kpi-val" id="kpi-sessions">0</div></div>
      <div class="card"><div class="kpi-label">待复习短语</div><div class="kpi-val flame" id="kpi-pending">0</div></div>
      <div class="card"><div class="kpi-label">已掌握短语</div><div class="kpi-val sage" id="kpi-mastered">0</div></div>
    </div>

    <div class="card form-card" style="margin-top:14px;">
      <div class="row" style="justify-content:space-between;">
        <strong style="font-size:14px;">Obsidian / Markdown 导出（点击就地预览）</strong>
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
        <button type="submit" class="btn primary" id="btn-add-tip">添加闪卡</button>
      </form>
    </div>

    <div class="filter-bar">
      <div class="chip-group" id="filter-status">
        <button type="button" class="chip active" data-status="all">活跃卡片</button>
        <button type="button" class="chip" data-status="pending">待复习</button>
        <button type="button" class="chip" data-status="mastered">已掌握</button>
        <button type="button" class="chip" data-status="archived">已归档</button>
      </div>
      <div class="chip-group" id="filter-kind">
        <button type="button" class="chip active" data-kind="all">全部类型</button>
        <button type="button" class="chip" data-kind="vocab">生词</button>
        <button type="button" class="chip" data-kind="stuck">卡壳</button>
        <button type="button" class="chip" data-kind="chinglish">纠错</button>
      </div>
    </div>

    <table>
      <thead>
        <tr>
          <th style="width:68px;">类型</th>
          <th style="width:23%;">单词 / 地道表达</th>
          <th style="width:24%;">中文解释</th>
          <th>聊天情境 / 原话</th>
          <th style="width:220px;">操作</th>
        </tr>
      </thead>
      <tbody id="tips-body"></tbody>
    </table>

    <h2>最近 Moku 对话记录（含口播、停顿与已捕获表达）</h2>
    <div class="card form-card" style="margin-bottom:12px;">
      <form id="chatlog-form" class="row">
        <input type="text" id="chatlog-q" placeholder="搜索口播或已捕获表达关键词（留空显示最近归档，如 coffee / decaf）">
        <button type="submit" class="btn">按需查询</button>
      </form>
    </div>
    <div id="chatlogs-list"><div class="card muted">暂无聊天归档记录。</div></div>

    <h2>历史会话复盘</h2>
    <div id="sessions-list"><div class="card muted">还没有会话记录，在板子上完成一次对话后会自动写入这里和 Obsidian vault。</div></div>
  </section>

  <section id="tab-topics" class="panel">
    <div class="card mission-banner">
      <div class="kpi-label">今日主线话题</div>
      <div style="font-size:19px;font-weight:700;margin-top:4px;" id="active-topic-title">-</div>
      <div class="muted" id="active-topic-summary" style="margin-top:4px;"></div>
    </div>

    <div class="card form-card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px;">
        <strong style="font-size:14px;">添加自定义话题或同步外部话题源</strong>
        <button class="btn" id="btn-fetch-hn">同步 Riffle / HN 话题</button>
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

    <details class="debug-box">
      <summary>调试信息：配对 Payload 与板端 SSH 快捷测试</summary>
      <div style="margin-top:10px;">
        <div class="kpi-label">配对 JSON Payload</div>
        <pre id="pair-json">-</pre>
        <div class="kpi-label" style="margin-top:14px;">板端 SSH 快捷测试命令</div>
        <pre>curl -sS -X POST http://127.0.0.1:18790/tools/set_moku_mood \\
  -H "Content-Type: application/json" \\
  -d '{"mood":"cheer","phrase":"Nailed it!"}'</pre>
      </div>
    </details>
  </section>
</div>

<div class="modal-backdrop" id="edit-modal" role="dialog" aria-modal="true" aria-labelledby="edit-modal-title">
  <div class="modal">
    <div class="modal-head">
      <strong id="edit-modal-title">编辑闪卡</strong>
      <button type="button" class="btn small ghost" id="btn-close-edit">关闭</button>
    </div>
    <form id="edit-form" class="modal-body">
      <input type="hidden" id="edit-id">
      <div class="field">
        <label for="edit-kind">类型</label>
        <select id="edit-kind">
          <option value="vocab">生词短语</option>
          <option value="stuck">卡壳表达</option>
          <option value="chinglish">中式纠错</option>
        </select>
      </div>
      <div class="field">
        <label for="edit-term">单词 / 地道表达</label>
        <input type="text" id="edit-term" required>
      </div>
      <div class="field">
        <label for="edit-meaning">中文解释</label>
        <input type="text" id="edit-meaning">
      </div>
      <div class="field">
        <label for="edit-context">聊天情境 / 原话</label>
        <input type="text" id="edit-context">
      </div>
      <div class="row" style="justify-content:flex-end;margin-top:14px;">
        <button type="button" class="btn" id="btn-cancel-edit">取消</button>
        <button type="submit" class="btn primary" id="btn-save-edit">保存修改</button>
      </div>
    </form>
  </div>
</div>

<div class="modal-backdrop" id="vault-modal" role="dialog" aria-modal="true" aria-labelledby="vault-modal-title">
  <div class="modal">
    <div class="modal-head">
      <strong id="vault-modal-title" style="font-family:ui-monospace,monospace;">-</strong>
      <button type="button" class="btn small ghost" id="btn-close-vault">关闭</button>
    </div>
    <div class="modal-body">
      <div class="md-preview" id="vault-modal-content"></div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const $ = (s) => document.querySelector(s);
let allTips = [];
let statusFilter = "all";
let kindFilter = "all";

const toast = (msg) => {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove("show"), 2000);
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
    $("#auth-err").textContent = "需要鉴权 Token，请在「设备配对」中填入正确的 MOKU_AUTH_TOKEN。";
  } else {
    $("#auth-err").textContent = "";
  }
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function renderTipsTable() {
  const kindMeta = (k) => {
    if (k === "vocab") return { label: "生词", cls: "" };
    if (k === "stuck") return { label: "卡壳", cls: "muted" };
    return { label: "纠错", cls: "muted" };
  };
  const filtered = allTips.filter(t => {
    const isArch = Boolean(t.archived);
    if (statusFilter === "archived") {
      if (!isArch) return false;
    } else {
      if (isArch) return false;
      if (statusFilter === "pending" && t.mastered) return false;
      if (statusFilter === "mastered" && !t.mastered) return false;
    }
    if (kindFilter !== "all" && (t.kind || "chinglish") !== kindFilter) return false;
    return true;
  });
  if (!filtered.length) {
    $("#tips-body").innerHTML = '<tr><td colspan="5" class="muted" style="text-align:center;padding:22px;">当前筛选下暂无词卡</td></tr>';
    return;
  }
  $("#tips-body").innerHTML = filtered.map(t => {
    const km = kindMeta(t.kind || "chinglish");
    const srsNote = (!t.archived && t.next_review_at && !t.is_due)
      ? `<div class="muted" style="font-size:11px;margin-top:3px;">巩固 ${Math.min(3, Number(t.review_stage || 1))}/3 · ${esc(t.next_review_at)} 复查</div>`
      : "";
    return `
    <tr>
      <td><span class="badge ${km.cls}">${km.label}</span></td>
      <td><strong>${esc(t.term || t.native_way)}</strong>${srsNote}</td>
      <td>${esc(t.meaning_zh || t.reason)}</td>
      <td class="muted">${esc(t.context || t.user_said)}</td>
      <td>
        <div class="actions">
          ${t.archived ? '' : `<button class="btn small ${t.mastered ? 'sage' : ''}" data-master="${esc(t.id)}" data-next="${t.mastered ? '0' : '1'}">${t.mastered ? '已掌握' : '掌握'}</button>`}
          <button class="btn small" data-archive="${esc(t.id)}" data-next-arch="${t.archived ? '0' : '1'}">${t.archived ? '取消归档' : '归档'}</button>
          <button class="btn small" data-edit="${esc(t.id)}">编辑</button>
          <button class="btn small danger" data-del="${esc(t.id)}">删除</button>
        </div>
      </td>
    </tr>
  `;
  }).join("");

  document.querySelectorAll("[data-master]").forEach(btn => {
    btn.onclick = async () => {
      const sy = window.scrollY;
      btn.disabled = true;
      try {
        await api(`/api/flashcards/${encodeURIComponent(btn.dataset.master)}/master`, {
          method: "POST",
          body: JSON.stringify({ mastered: btn.dataset.next === "1" })
        });
        toast(btn.dataset.next === "1" ? "已标记掌握" : "已恢复复习");
        await loadReviews();
        window.scrollTo(0, sy);
      } catch (e) { toast(e.message); btn.disabled = false; }
    };
  });

  document.querySelectorAll("[data-archive]").forEach(btn => {
    btn.onclick = async () => {
      const sy = window.scrollY;
      btn.disabled = true;
      try {
        const nextArch = btn.dataset.nextArch === "1";
        await api(`/api/flashcards/${encodeURIComponent(btn.dataset.archive)}/archive`, {
          method: "POST",
          body: JSON.stringify({ archived: nextArch })
        });
        toast(nextArch ? "已归档词卡并移出待复习" : "已恢复到活跃词卡");
        await loadReviews();
        window.scrollTo(0, sy);
      } catch (e) { toast(e.message); btn.disabled = false; }
    };
  });

  document.querySelectorAll("[data-edit]").forEach(btn => {
    btn.onclick = () => {
      const card = allTips.find(x => x.id === btn.dataset.edit);
      if (!card) return;
      $("#edit-id").value = card.id;
      $("#edit-kind").value = card.kind || "chinglish";
      $("#edit-term").value = card.term || card.native_way || "";
      $("#edit-meaning").value = card.meaning_zh || card.reason || "";
      $("#edit-context").value = card.context || card.user_said || "";
      $("#edit-modal").classList.add("open");
    };
  });

  document.querySelectorAll("[data-del]").forEach(btn => {
    btn.onclick = async () => {
      const cid = btn.dataset.del;
      if (btn.dataset.armed !== "1") {
        btn.dataset.armed = "1";
        btn.textContent = "确认删";
        setTimeout(() => { if (btn.dataset.armed === "1") { btn.dataset.armed = "0"; btn.textContent = "删除"; } }, 3000);
        return;
      }
      const sy = window.scrollY;
      btn.disabled = true;
      try {
        await api(`/api/flashcards/${encodeURIComponent(cid)}/delete`, { method: "POST", body: "{}" });
        toast("已删除词卡并同步 Obsidian");
        await loadReviews();
        window.scrollTo(0, sy);
      } catch (e) { toast(e.message); btn.disabled = false; }
    };
  });
}

async function loadReviews() {
  const data = await api("/api/reviews");
  $("#kpi-streak").textContent = data.streak_days;
  $("#kpi-total-days").textContent = `累计 ${data.total_practice_days ?? data.streak_days ?? 0} 天`;
  $("#kpi-sessions").textContent = data.sessions_count;
  $("#kpi-pending").textContent = data.pending_count;
  $("#kpi-mastered").textContent = data.mastered_count;

  const vf = data.vault_files || [];
  $("#vault-files").innerHTML = vf.length
    ? vf.map(f => `<button type="button" class="vault-pill" data-vault="${esc(f)}">${esc(f)}</button>`).join("")
    : '<span class="muted">暂无导出文件</span>';

  document.querySelectorAll("[data-vault]").forEach(pill => {
    pill.onclick = async () => {
      try {
        const res = await api(`/api/vault/${encodeURIComponent(pill.dataset.vault)}`);
        $("#vault-modal-title").textContent = res.filename;
        $("#vault-modal-content").textContent = res.content;
        $("#vault-modal").classList.add("open");
      } catch (e) { toast(e.message); }
    };
  });

  allTips = data.tips || [];
  renderTipsTable();

  const fmtDur = (sec) => {
    const s = Math.max(0, Math.round(Number(sec || 0)));
    if (!s) return "";
    return s >= 60 ? `${Math.floor(s / 60)}分${s % 60}秒` : `${s}秒`;
  };
  const modeLabel = (m) => (String(m || "").toLowerCase() === "omni" ? "拍物开聊" : "语伴闲聊");
  const renderMetricsDebug = (m) => {
    if (!m || typeof m !== "object" || !Object.keys(m).length) return "";
    const turns = Number(m.turns_count || 0);
    const inter = Number(m.interrupted_count || 0);
    const interRate = turns > 0 ? `${Math.round((inter / turns) * 100)}%` : "0%";
    const vCalls = Number(m.vision_calls || 0);
    const vOk = Number(m.vision_ok || 0);
    const vCache = Number(m.vision_cache_hits || 0);
    const vAvg = Number(m.vision_avg_ms || 0);
    const modelsObj = (m.vision_models && typeof m.vision_models === "object") ? m.vision_models : {};
    const modelsText = Object.entries(modelsObj).map(([k, v]) => `${k} ×${v}`).join(" / ");
    const items = [
      `<span>口播轮次 <strong>${turns}</strong></span>`,
      `<span>打断 <strong>${inter}</strong> (${interRate})</span>`,
      `<span>捕获词卡 <strong>${Number(m.cards_captured || 0)}</strong></span>`,
    ];
    if (vCalls > 0) {
      items.push(`<span>识图 <strong>${vOk}/${vCalls}</strong>（缓存命中 ${vCache}，均耗 ${vAvg}ms）</span>`);
      if (modelsText) items.push(`<span>视觉模型 <strong>${esc(modelsText)}</strong></span>`);
    }
    return `
      <details class="debug-box session-metrics">
        <summary>运行账本（轮次 / 打断 / 视觉模型）</summary>
        <div class="metrics-grid">${items.join("")}</div>
      </details>
    `;
  };

  const sessions = data.sessions || [];
  $("#sessions-list").innerHTML = sessions.length
    ? sessions.map(s => {
      const m = (s.metrics && typeof s.metrics === "object") ? s.metrics : {};
      const bizBits = [];
      const durTxt = fmtDur(m.duration_s);
      if (durTxt) bizBits.push(`时长 ${durTxt}`);
      if (Number(m.cards_captured || 0) > 0) bizBits.push(`捕获 ${Number(m.cards_captured)} 张词卡`);
      const bizLine = bizBits.length ? ` · ${bizBits.join(" · ")}` : "";
      return `
      <div class="card session-item">
        <div class="row" style="justify-content:space-between;">
          <div><span class="badge muted">${modeLabel(s.mode)}</span> <strong style="margin-left:6px;">Session #${s.id}</strong></div>
          <span class="muted">${esc(s.created_at)} · 连胜 ${s.streak_days} 天${bizLine}</span>
        </div>
        <div style="margin-top:8px;">${esc(s.summary)}</div>
        ${s.llm_notes ? `<div class="muted" style="margin-top:8px;white-space:pre-wrap;border-top:1px solid var(--border);padding-top:8px;">${esc(s.llm_notes)}</div>` : ""}
        ${renderMetricsDebug(m)}
      </div>
    `;
    }).join("")
    : '<div class="card muted">还没有会话记录，在板子上完成一次对话后会自动写入这里和 Obsidian vault。</div>';
}

function renderTopicBadges(t) {
  const srcMap = {
    riffle: { label: "Riffle 简报", cls: "flame" },
    hn: { label: "HN 热门", cls: "muted" },
    custom: { label: "自定义", cls: "ok" },
    builtin: { label: "内置精选", cls: "muted" },
  };
  const info = srcMap[t.source] || { label: esc(t.source || "话题"), cls: "muted" };
  if (t.active) {
    const extra = t.source === "riffle" ? ` <span class="badge flame">Riffle 简报</span>` : "";
    return `<span class="badge ok">今日主线</span>${extra}`;
  }
  return `<span class="badge ${info.cls}">${info.label}</span>`;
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
          ${renderTopicBadges(t)}
          <strong style="margin-left:8px;">${esc(t.title)}</strong>
        </div>
        <div class="muted" style="margin-top:4px;">${esc(t.summary)} ${t.url ? `· <a href="${esc(t.url)}" target="_blank" rel="noopener">原文 ↗</a>` : ""}</div>
      </div>
      ${t.active ? '' : `<button class="btn small" data-activate="${t.id}">设为主线</button>`}
    </div>
  `).join("");

  document.querySelectorAll("[data-activate]").forEach(btn => {
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        await api("/api/topics", { method: "POST", body: JSON.stringify({ action: "activate", topic_id: Number(btn.dataset.activate) }) });
        toast("已切换今日话题");
        loadTopics(false);
      } catch (e) { toast(e.message); btn.disabled = false; }
    };
  });
  return data;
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
      const turnsHtml = turns.map(t => {
        const spk = String(t.speaker || "moku").toLowerCase();
        const tag = spk === "user_quote"
          ? '<span class="badge" style="font-size:11px;">捕获原话</span>'
          : (spk === "user" ? '<span class="badge ok" style="font-size:11px;">你</span>' : '<span class="muted">[Moku]</span>');
        const gapBadge = (Number(t.gap_s || 0) >= 6)
          ? ` <span class="badge muted" style="font-size:11px;">停顿 ${Number(t.gap_s).toFixed(1)}s</span>`
          : "";
        return `
        <div style="margin-top:5px;font-size:13px;">
          ${tag}${gapBadge} ${esc(t.text)}
        </div>
      `;
      }).join("");
      return `
        <div class="card session-item">
          <div class="row" style="justify-content:space-between;">
            <div>
              <span class="badge muted">${esc(l.log_date)}</span>
              <span class="badge muted" style="margin-left:4px;">${esc(l.mode)}</span>
              <strong style="margin-left:6px;">${esc(l.topic || l.session_key)}</strong>
            </div>
            <span class="muted">${(l.turns || []).length} 条</span>
          </div>
          <div style="margin-top:6px;">${turnsHtml}</div>
        </div>
      `;
    }).join("")
    : '<div class="card muted">未找到匹配的聊天归档记录。</div>';
}

document.querySelectorAll("#filter-status .chip").forEach(ch => {
  ch.onclick = () => {
    document.querySelectorAll("#filter-status .chip").forEach(x => x.classList.remove("active"));
    ch.classList.add("active");
    statusFilter = ch.dataset.status;
    renderTipsTable();
  };
});
document.querySelectorAll("#filter-kind .chip").forEach(ch => {
  ch.onclick = () => {
    document.querySelectorAll("#filter-kind .chip").forEach(x => x.classList.remove("active"));
    ch.classList.add("active");
    kindFilter = ch.dataset.kind;
    renderTipsTable();
  };
});

const closeEdit = () => $("#edit-modal").classList.remove("open");
const closeVault = () => $("#vault-modal").classList.remove("open");
$("#btn-close-edit").onclick = closeEdit;
$("#btn-cancel-edit").onclick = closeEdit;
$("#btn-close-vault").onclick = closeVault;
$("#edit-modal").onclick = (ev) => { if (ev.target === $("#edit-modal")) closeEdit(); };
$("#vault-modal").onclick = (ev) => { if (ev.target === $("#vault-modal")) closeVault(); };
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { closeEdit(); closeVault(); } });

$("#edit-form").onsubmit = async (ev) => {
  ev.preventDefault();
  const btn = $("#btn-save-edit");
  const sy = window.scrollY;
  btn.disabled = true;
  try {
    const cid = $("#edit-id").value;
    await api(`/api/flashcards/${encodeURIComponent(cid)}/update`, {
      method: "POST",
      body: JSON.stringify({
        kind: $("#edit-kind").value,
        term: $("#edit-term").value,
        meaning_zh: $("#edit-meaning").value,
        context: $("#edit-context").value,
      })
    });
    closeEdit();
    toast("词卡已更新并同步 Obsidian");
    await loadReviews();
    window.scrollTo(0, sy);
  } catch (e) { toast(e.message); } finally { btn.disabled = false; }
};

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
  const btn = $("#btn-refresh-review");
  btn.disabled = true;
  Promise.all([loadReviews(), loadChatLogs($("#chatlog-q").value || "")])
    .then(() => toast("已刷新"))
    .catch(e => toast(e.message))
    .finally(() => { btn.disabled = false; });
};
$("#chatlog-form").onsubmit = (ev) => {
  ev.preventDefault();
  loadChatLogs($("#chatlog-q").value || "").then(() => toast("已更新对话记录")).catch(e => toast(e.message));
};
$("#btn-fetch-hn").onclick = () => {
  const btn = $("#btn-fetch-hn");
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = "同步中...";
  loadTopics(true)
    .then((data) => {
      if (data && data.source_used === "riffle") {
        toast(`已同步 Riffle 今日简报话题（${data.fetched_count || 0} 条）`);
      } else {
        toast("已更新 HN 英文话题");
      }
    })
    .catch(e => toast(e.message))
    .finally(() => { btn.disabled = false; btn.textContent = prev; });
};
$("#tip-form").onsubmit = async (ev) => {
  ev.preventDefault();
  const btn = $("#btn-add-tip");
  btn.disabled = true;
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
    await loadReviews();
  } catch (e) { toast(e.message); } finally { btn.disabled = false; }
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
