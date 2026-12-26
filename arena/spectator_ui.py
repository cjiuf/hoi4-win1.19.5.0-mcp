# -*- coding: utf-8 -*-
"""进程外 Web / OBS 观战台单页前端模板（零外部 CDN 依赖、支持 ?obs=1 透明叠加模式）。"""
from __future__ import annotations

SPECTATOR_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>SiliconOKW Arena — 多国 AI 观战台</title>
<style>
  :root {
    --bg: #0b101b; --card: #121a2a; --border: #23304a;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --ok: #22c55e; --warn: #f59e0b; --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, "Segoe UI", sans-serif; background: var(--bg); color: var(--text); }
  body.obs { background: transparent; }
  header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 12px 18px; border-bottom: 1px solid var(--border); background: rgba(18,26,42,0.92);
  }
  .title { font-weight: 700; letter-spacing: 0.5px; font-size: 16px; }
  .pills { display: flex; gap: 10px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .pill { background: #1a2438; border: 1px solid var(--border); padding: 4px 10px; border-radius: 999px; }
  .pill b { color: var(--text); }
  main { display: grid; grid-template-columns: 1.25fr 1fr; gap: 14px; padding: 14px; }
  body.obs main { grid-template-columns: 1fr; }
  .card {
    background: rgba(18,26,42,0.88); border: 1px solid var(--border);
    border-radius: 10px; padding: 12px 14px; overflow: hidden;
  }
  .card h2 { margin: 0 0 10px; font-size: 13px; text-transform: uppercase; letter-spacing: 0.8px; color: var(--accent); }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid rgba(35,48,74,0.6); }
  th { color: var(--muted); font-weight: 600; }
  .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
  .feed { max-height: 290px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
  .item { background: rgba(11,16,27,0.75); border-left: 3px solid var(--accent); padding: 7px 10px; border-radius: 6px; font-size: 12px; line-height: 1.45; }
  .item.cable { border-left-color: var(--warn); }
  .item.err { border-left-color: var(--err); }
  .meta-line { display: flex; justify-content: space-between; color: var(--muted); font-size: 11px; margin-bottom: 3px; }
  svg { width: 100%; height: 190px; background: rgba(11,16,27,0.55); border-radius: 8px; }
  .legend { display: flex; gap: 12px; flex-wrap: wrap; font-size: 11px; color: var(--muted); margin-top: 6px; }
</style>
</head>
<body>
<header>
  <div class="title">SILICONOKW ARENA · 多国大模型观战台</div>
  <div class="pills">
    <span class="pill">日期 <b id="m-date">--</b></span>
    <span class="pill">模式 <b id="m-mode">--</b></span>
    <span class="pill">回合/节拍 <b id="m-turn">0</b></span>
    <span class="pill">状态 <b id="m-status">idle</b></span>
    <span class="pill">H3 拦截 <b id="m-h3">0</b></span>
  </div>
</header>
<main>
  <section style="display:flex;flex-direction:column;gap:14px;">
    <div class="card">
      <h2>参战各国态势（真实上帝视角）</h2>
      <table>
        <thead><tr><th>国家</th><th>大脑</th><th>民工/军工/船坞</th><th>师数</th><th>州数</th><th>队列</th><th>战态</th></tr></thead>
        <tbody id="tb-countries"></tbody>
      </table>
    </div>
    <div class="card">
      <h2>工业总产力（总工厂数）演变曲线</h2>
      <svg id="chart" viewBox="0 0 600 190" preserveAspectRatio="none"></svg>
      <div class="legend" id="chart-legend"></div>
    </div>
    <div class="card">
      <h2>快脑 H1 落令实况</h2>
      <div class="feed" id="feed-exec"></div>
    </div>
  </section>
  <section style="display:flex;flex-direction:column;gap:14px;">
    <div class="card">
      <h2>多国战略思维链（实时推送）</h2>
      <div class="feed" id="feed-thoughts" style="max-height:360px;"></div>
    </div>
    <div class="card">
      <h2>秘密外交电报局</h2>
      <div class="feed" id="feed-diplo" style="max-height:260px;"></div>
    </div>
  </section>
</main>
<script>
if (new URLSearchParams(location.search).get("obs") === "1") {
  document.body.classList.add("obs");
}
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
}
function renderChart(timeline, roster) {
  const svg = document.getElementById("chart");
  const leg = document.getElementById("chart-legend");
  if (!timeline || timeline.length < 1) { svg.innerHTML = ""; leg.innerHTML = ""; return; }
  const tags = Object.keys(timeline[timeline.length - 1].countries || {});
  let maxV = 10;
  for (const pt of timeline) {
    for (const t of tags) {
      const v = ((pt.countries || {})[t] || {}).total_factories || 0;
      if (v > maxV) maxV = v;
    }
  }
  const W = 600, H = 190, pad = 16;
  const n = Math.max(1, timeline.length - 1);
  let lines = "";
  let legHtml = "";
  for (const t of tags) {
    const col = ((roster || {})[t] || {}).color || "#38bdf8";
    const pts = timeline.map((pt, idx) => {
      const v = ((pt.countries || {})[t] || {}).total_factories || 0;
      const x = pad + (idx / n) * (W - pad * 2);
      const y = H - pad - (v / maxV) * (H - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ");
    lines += `<polyline fill="none" stroke="${esc(col)}" stroke-width="2.2" points="${pts}" />`;
    legHtml += `<span><span class="dot" style="background:${esc(col)}"></span>${esc(t)}</span>`;
  }
  svg.innerHTML = lines;
  leg.innerHTML = legHtml;
}
function renderState(d) {
  const m = d.meta || {};
  document.getElementById("m-date").textContent = m.date || "--";
  document.getElementById("m-mode").textContent = d.mode || "--";
  document.getElementById("m-turn").textContent = d.mode === "realtime" ? (m.tick || 0) : (m.turn || 0);
  document.getElementById("m-status").textContent = m.status || "idle";
  document.getElementById("m-h3").textContent = m.h3_skip_count || 0;

  const roster = d.roster || {};
  const latest = d.latest_countries || {};
  const tags = Object.keys(latest);
  document.getElementById("tb-countries").innerHTML = tags.map(t => {
    const c = latest[t] || {};
    const r = roster[t] || {};
    const col = r.color || "#38bdf8";
    const war = c.at_war ? `<span style="color:#ef4444">交战(${esc((c.enemies||[]).join(","))})</span>` : `<span style="color:#22c55e">和平</span>`;
    return `<tr><td><span class="dot" style="background:${esc(col)}"></span><b>${esc(t)}</b></td><td>${esc(r.model_label||"")}</td><td>${c.civ||0} / ${c.mic||0} / ${c.dockyards||0}</td><td>${c.divisions||0}</td><td>${c.states||0}</td><td>${c.cq_len||0}</td><td>${war}</td></tr>`;
  }).join("");

  renderChart(d.timeline || [], roster);

  document.getElementById("feed-thoughts").innerHTML = (d.thoughts || []).slice().reverse().map(x => {
    const cls = x.ok ? "item" : "item err";
    const body = x.ok ? esc(x.thought_summary || "(无摘要)") : esc(x.error || "思考失败");
    return `<div class="${cls}"><div class="meta-line"><span><b>${esc(x.tag)}</b> · ${esc(x.model_label)}</span><span>${esc(x.date)} · ${x.think_ms||0}ms · 意图 ${x.intents_count||0}</span></div><div>${body}</div></div>`;
  }).join("");

  document.getElementById("feed-diplo").innerHTML = (d.diplomacy || []).slice().reverse().map(c =>
    `<div class="item cable"><div class="meta-line"><span><b>${esc(c.from)} → ${esc(c.to)}</b></span><span>${esc(c.date)}</span></div><div>${esc(c.content)}</div></div>`
  ).join("");

  document.getElementById("feed-exec").innerHTML = (d.executions || []).slice().reverse().map(e => {
    const cls = e.status === "executed" ? "item" : "item err";
    return `<div class="${cls}"><div class="meta-line"><span><b>${esc(e.tag)}</b> · ${esc(e.kind)}</span><span>${esc(e.status)} · ${e.elapsed_us||0}µs</span></div><div>state=${esc(e.state_id||"-")} ${esc(e.reason||"")}</div></div>`;
  }).join("");
}
async function poll() {
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    if (r.ok) renderState(await r.json());
  } catch (_e) {}
}
poll();
setInterval(poll, 1500);
</script>
</body>
</html>
"""
