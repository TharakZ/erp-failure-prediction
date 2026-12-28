/* ERP Failure Prediction dashboard.
 * Talks to the FastAPI service (same origin, or window.ERP_API / ?api=...).
 * Demo mode (?demo, or no API reachable) reads the snapshot in ./demo/*.json, so the page can
 * be deployed on its own (e.g. Vercel) and still show a recorded run. */
const params = new URLSearchParams(location.search);
const API = params.get("api") || window.ERP_API || "";
let DEMO = params.has("demo");
const POLL_MS = 3000;
const charts = {};
let state = { threshold: 0.5, incidents: [], selected: null, view: "overview" };

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
const hhmm = (t) => (t ? t.slice(11, 16) : "");
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

const DEMO_FILES = { "/api/status": "status", "/api/timeline": "timeline", "/api/signals": "signals",
                     "/api/incidents": "incidents", "/api/model": "model" };

async function api(path, opts) {
  const base = path.split("?")[0];
  if (DEMO) {
    if (!DEMO_FILES[base]) throw new Error("not available in demo mode");
    return (await fetch(`demo/${DEMO_FILES[base]}.json`)).json();
  }
  const r = await fetch(API + path, opts);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

/* ------------------------------------------------------------------ tabs */
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${b.dataset.view}`));
  state.view = b.dataset.view;
  refreshView();
}));
$("#tl-points").addEventListener("change", () => loadTimeline());

/* ------------------------------------------------------------------ helpers */
function level(r, th) { return r >= th ? "red" : r >= th * 0.6 ? "amber" : "green"; }
function color(lvl) { return lvl === "red" ? css("--bad") : lvl === "amber" ? css("--warn") : css("--good"); }

function lineChart(id, cfg) {
  if (charts[id]) charts[id].destroy();
  const ink = css("--muted"), grid = css("--line");
  charts[id] = new Chart(document.getElementById(id), {
    type: "line", data: cfg.data,
    options: {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
      plugins: { legend: { display: cfg.legend ?? true, labels: { color: ink, boxWidth: 12, font: { size: 11 } } },
                 tooltip: { callbacks: cfg.tooltip || {} } },
      scales: {
        x: { ticks: { color: ink, maxTicksLimit: 8, maxRotation: 0, font: { size: 11 } }, grid: { display: false } },
        y: { min: cfg.min, max: cfg.max, ticks: { color: ink, font: { size: 11 } }, grid: { color: grid } },
      },
    },
  });
  return charts[id];
}

/* ------------------------------------------------------------------ overview */
function renderStatus(s) {
  $("#erp-name").textContent = `${s.erp} · v${s.version}`;
  $("#mode-badge").textContent = DEMO ? "DEMO SNAPSHOT" : s.mode === "live" ? "LIVE" : "REPLAY";
  $("#llm-badge").textContent = s.llm.enabled ? `LLM ${s.llm.model}` : "LLM off (template explanations)";
  $("#synthetic-banner").hidden = !s.synthetic;
  const err = s.service && s.service.last_error;
  $("#error-banner").hidden = !err || DEMO;
  $("#error-banner").textContent = err ? `Service error: ${err}` : "";
  state.threshold = s.threshold;
  const p = s.latest;
  if (!p) return;
  const prog = s.progress && s.progress.total ? ` · replay ${s.progress.done}/${s.progress.total} min` : "";
  $("#clock").textContent = `${p.t.replace("T", " ").replace("Z", " UTC")}${prog}`;
  const lvl = level(p.risk, s.threshold);
  $("#risk-value").textContent = num(p.risk);
  $("#risk-value").style.color = color(lvl);
  $("#risk-fill").style.width = `${Math.min(100, p.risk * 100)}%`;
  $("#risk-fill").style.background = color(lvl);
  $("#risk-th").style.left = `${s.threshold * 100}%`;
  $("#risk-state").textContent = p.alert ? "ALERT — failure likely within 30 minutes"
    : lvl === "amber" ? "Elevated — watching" : "Normal";
  $("#risk-state").style.color = p.alert ? css("--bad") : "";
  $("#risk-card").classList.toggle("alert", p.alert);
  $("#pulse").classList.toggle("alert", p.alert);
  $("#p-value").textContent = num(p.p_failure);
  $("#a-value").textContent = num(p.anomaly);
  $("#tte-value").textContent = p.tte_min >= 120 ? "> 2 h" : `${num(p.tte_min, 0)} min`;
  $("#tte-label").textContent = p.tte_min >= 120 ? "to exhaustion" : `until ${p.tte_signal} limit`;

  $("#components").innerHTML = Object.entries(p.components).map(([c, v]) => {
    const l = level(v, s.threshold);
    return `<div class="comp"><span class="light ${l === "green" ? "" : l}"></span><div><b>${esc(c)}</b><small>${num(v)}</small></div></div>`;
  }).join("");
  const maxC = Math.max(...p.drivers.map((d) => d.contribution), 0.0001);
  $("#drivers tbody").innerHTML = p.drivers.length ? p.drivers.map((d) => `
    <tr><td><span class="code">${esc(d.signal)}</span><div class="bar" style="width:${(d.contribution / maxC) * 100}%"></div></td>
        <td class="num">${num(d.value, 3)}</td>
        <td class="num muted">normal ${num(d.normal_low, 2)}–${num(d.normal_high, 2)}</td>
        <td class="num muted">${d.trend_per_min > 0 ? "▲" : d.trend_per_min < 0 ? "▼" : ""} ${num(d.trend_per_min, 3)}/min</td></tr>`).join("")
    : `<tr><td class="muted">No signal is pushing the risk up.</td></tr>`;

  const inc = s.open_incident || (state.incidents[0] && state.incidents[0].explanation ? state.incidents[0] : null);
  if (inc && inc.explanation) $("#explanation").innerHTML = explanationHtml(inc.explanation, inc.meta, inc.end ? `Last alert (${hhmm(inc.start)}–${hhmm(inc.end)})` : `Active alert since ${hhmm(inc.start)}`);
  $("#explain-btn").disabled = DEMO;
}

function explanationHtml(e, meta, heading) {
  const m = meta || {};
  const src = m.source === "llm" ? `<span class="chip good">LLM · ${esc(m.model || "")} · ${num(m.latency_total_s, 1)} s</span>`
    : `<span class="chip">template fallback</span>`;
  const valid = m.source === "llm" ? `<span class="chip good">validator passed</span>`
    : (m.problems && m.problems.length ? `<span class="chip bad" title="${esc(m.problems.join("; "))}">validator: ${m.problems.length} issue(s)</span>` : "");
  return `<div class="expl">
    ${heading ? `<div class="muted small">${esc(heading)}</div>` : ""}
    <h3>${esc(e.summary)}</h3>
    <p><b>Likely cause:</b> ${esc(e.likely_cause)}</p>
    <p><b>Impact:</b> ${esc(e.impact)}</p>
    <div class="cols">
      <div><div class="label">Evidence</div><ul>${(e.evidence || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div><div class="label">Recommended actions</div><ol>${(e.actions || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ol></div>
    </div>
    <div class="chips"><span class="chip">confidence: ${esc(e.confidence)}</span>${src}${valid}
      ${(m.runbook || []).map((r) => `<span class="chip">runbook: ${esc(r)}</span>`).join("")}</div>
  </div>`;
}

$("#explain-btn").addEventListener("click", async () => {
  const b = $("#explain-btn");
  b.disabled = true; b.textContent = "Explaining…";
  try {
    const r = await api("/api/explain", { method: "POST" });
    $("#explanation").innerHTML = explanationHtml(r.explanation, r.meta, "On-demand explanation of the latest minute");
  } catch (e) { $("#explanation").innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  b.disabled = false; b.textContent = "Explain now";
});

/* ------------------------------------------------------------------ timeline */
async function loadTimeline() {
  const d = await api(`/api/timeline?points=${$("#tl-points").value}`);
  const labels = d.points.map((p) => hhmm(p.t));
  const idx = Object.fromEntries(d.points.map((p, i) => [p.t, i]));
  const ev = (type) => d.points.map((p) => (d.events.some((e) => e.type === type && e.t === p.t) ? p.risk : null));
  const point = (c) => ({ type: "line", showLine: false, pointRadius: 6, pointHoverRadius: 7, pointBackgroundColor: c, borderColor: c });
  lineChart("timeline-chart", {
    min: 0, max: 1,
    data: { labels, datasets: [
      { label: "Risk", data: d.points.map((p) => p.risk), borderColor: css("--accent"), backgroundColor: css("--accent"), borderWidth: 2, pointRadius: 0, tension: .2 },
      { label: "Classifier P", data: d.points.map((p) => p.p_failure), borderColor: css("--muted"), borderWidth: 1, pointRadius: 0, borderDash: [2, 2] },
      { label: "Threshold", data: d.points.map(() => d.threshold), borderColor: css("--bad"), borderWidth: 1, pointRadius: 0, borderDash: [6, 4] },
      { label: "Fault injected", data: ev("fault_injected"), ...point("#e69f00") },
      { label: "Alert", data: ev("alert"), ...point(css("--accent")) },
      { label: "Failure", data: ev("failure"), ...point(css("--bad")) },
    ] },
    tooltip: { title: (items) => d.points[items[0].dataIndex].t.replace("T", " ") },
  });
  void idx;
}

/* ------------------------------------------------------------------ forecasts */
async function loadForecasts() {
  const d = await api("/api/signals?points=120");
  const grid = $("#forecast-grid");
  const names = Object.keys(d.series);
  if (grid.children.length !== names.length) {
    grid.innerHTML = names.map((n) => `<div class="card"><div class="label code">${esc(n)}</div>
      <p class="muted small">${esc(d.series[n].unit)}</p><div class="chart"><canvas id="fc-${n}"></canvas></div></div>`).join("");
  }
  for (const n of names) {
    const s = d.series[n], f = d.forecasts[n];
    const hist = s.points.map((p) => p.v);
    const labels = s.points.map((p) => hhmm(p.t));
    const fut = f ? f.points.slice(1) : [];
    const all = labels.concat(fut.map((p) => hhmm(p.t)));
    const pad = (arr, before, after) => Array(before).fill(null).concat(arr, Array(after).fill(null));
    const ds = [
      { label: "Observed", data: pad(hist, 0, fut.length), borderColor: css("--accent"), borderWidth: 2, pointRadius: 0 },
    ];
    if (f) {
      ds.push({ label: "Forecast", data: pad([hist[hist.length - 1], ...fut.map((p) => p.v)], hist.length - 1, 0),
                borderColor: css("--warn"), borderDash: [5, 4], borderWidth: 2, pointRadius: 0 });
      ds.push({ label: `Limit (${f.limit})`, data: all.map(() => f.limit), borderColor: css("--bad"), borderWidth: 1, pointRadius: 0, borderDash: [2, 3] });
    }
    if (s.normal) {
      ds.push({ label: "Normal range", data: all.map(() => s.normal.p95), borderColor: "transparent",
                backgroundColor: "rgba(31,138,91,.12)", fill: "+1", pointRadius: 0 });
      ds.push({ label: "_low", data: all.map(() => s.normal.p5), borderColor: "transparent", pointRadius: 0 });
    }
    const max = f ? Math.max(f.limit * 1.05, ...hist.filter((v) => v !== null)) : undefined;
    lineChart(`fc-${n}`, { data: { labels: all, datasets: ds }, min: 0, max, legend: false });
  }
}

/* ------------------------------------------------------------------ incidents */
async function loadIncidents() {
  state.incidents = await api("/api/incidents");
  const list = $("#incident-list");
  if (!state.incidents.length) { list.innerHTML = `<li class="muted">No alerts yet.</li>`; return; }
  list.innerHTML = state.incidents.map((i) => `<li data-id="${i.id}" class="${state.selected === i.id ? "active" : ""}">
    <b>${esc(i.explanation ? i.explanation.summary : "Alert (explanation pending)")}</b>
    <small>${i.start.replace("T", " ").slice(0, 16)}${i.end ? " – " + hhmm(i.end) : " · active"} · peak ${num(i.peak_risk)}${i.run_id ? " · " + esc(i.run_id) : ""}</small></li>`).join("");
  list.querySelectorAll("li[data-id]").forEach((li) => li.addEventListener("click", () => { state.selected = +li.dataset.id; renderIncident(); loadIncidents(); }));
  if (state.selected === null) state.selected = state.incidents[0].id;
  renderIncident();
}

function renderIncident() {
  const i = state.incidents.find((x) => x.id === state.selected);
  if (!i) return;
  const f = i.facts || {};
  const drivers = (f.top_drivers || []).map((d) => `<tr><td class="code">${esc(d.signal)}</td><td>${num(d.current_value, 3)}</td>
    <td class="muted">${num(d.normal_range[0], 2)}–${num(d.normal_range[1], 2)}</td><td class="muted">${num(d.trend_per_minute, 4)}/min</td></tr>`).join("");
  $("#incident-detail").innerHTML = `
    ${i.explanation ? explanationHtml(i.explanation, i.meta, `Alert ${i.start.replace("T", " ").slice(0, 16)} UTC · peak risk ${num(i.peak_risk)}`) : `<p class="muted">Explanation pending…</p>`}
    ${drivers ? `<div class="label" style="margin-top:18px">Fact sheet given to the LLM</div>
      <table class="simple"><thead><tr><th>Signal</th><th>Value</th><th>Normal</th><th>Trend</th></tr></thead><tbody>${drivers}</tbody></table>` : ""}
    ${f.forecast_exhaustion ? `<p class="small">Forecast: <span class="code">${esc(f.forecast_exhaustion.signal)}</span> reaches its limit in ${num(f.forecast_exhaustion.minutes_until_limit, 1)} min.</p>` : ""}
    ${(f.recent_log_lines || []).length ? `<div class="label" style="margin-top:14px">Recent log lines</div><pre class="logs">${esc(f.recent_log_lines.join("\n"))}</pre>` : ""}`;
}

/* ------------------------------------------------------------------ model */
async function loadModel() {
  const m = await api("/api/model");
  const f = m.fusion || {};
  const v = m.validation || {};
  $("#model-card").innerHTML = `<div class="label">Fused risk score</div>
    <div class="formula">risk = ${num(f.w_clf, 1)} × P(failure) + ${num(f.w_anom, 1)} × anomaly + ${num(f.w_fore, 1)} × exhaustion</div>
    <p>Alert when risk ≥ <b>${num(f.threshold, 3)}</b> for <b>${f.consecutive}</b> consecutive minutes.</p>
    <table class="simple"><tbody>
      <tr><th>Trained</th><td>${esc((m.trained_at || "").slice(0, 16).replace("T", " "))}${m.synthetic ? " · <b>synthetic test data</b>" : ""}</td></tr>
      <tr><th>Runs</th><td>${m.runs} (train ${m.split_sizes?.train}, validation ${m.split_sizes?.val}, test ${m.split_sizes?.test})</td></tr>
      <tr><th>Validation F1</th><td>${num(v.f1)} (precision ${num(v.precision)}, recall ${num(v.recall)})</td></tr>
      <tr><th>Median warning</th><td>${num(v.lead_median, 1)} min before failure</td></tr></tbody></table>`;
  const imp = Object.entries(m.top_features || {}).slice(0, 12);
  if (charts["importance-chart"]) charts["importance-chart"].destroy();
  charts["importance-chart"] = new Chart(document.getElementById("importance-chart"), {
    type: "bar", data: { labels: imp.map(([k]) => k), datasets: [{ data: imp.map(([, x]) => x), backgroundColor: css("--accent") }] },
    options: { indexAxis: "y", responsive: true, maintainAspectRatio: false, animation: false, plugins: { legend: { display: false } },
               scales: { x: { ticks: { color: css("--muted"), callback: (x) => `${Math.round(x * 100)}%` }, grid: { color: css("--line") } },
                         y: { ticks: { color: css("--muted"), font: { size: 10 } }, grid: { display: false } } } },
  });
  const ev = m.evaluation;
  $("#eval-card").innerHTML = ev ? `<div class="label">Test-set evaluation ${ev.synthetic ? "(synthetic test data — not results)" : ""}</div>
    <table class="simple"><thead><tr>${Object.keys(ev.systems[0]).map((k) => `<th>${esc(k)}</th>`).join("")}</tr></thead>
    <tbody>${ev.systems.map((r) => `<tr class="${r.System.startsWith("Proposed") ? "hl" : ""}">${Object.values(r).map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</tbody></table>
    <p class="small muted">H1 McNemar p = ${num(ev.h1.p, 4)} · H2 Wilcoxon p = ${num(ev.h2.p, 4)} · H3 PR-AUC ${num(ev.h3.ap_full, 3)} vs ${num(ev.h3.ap_metrics, 3)} (p = ${num(ev.h3.p, 4)})</p>`
    : `<p class="muted">Run <span class="code">python evaluation/evaluate.py</span> to see test-set results here.</p>`;
}

/* ------------------------------------------------------------------ polling */
async function refreshView() {
  try {
    if (state.view === "timeline") await loadTimeline();
    else if (state.view === "forecasts") await loadForecasts();
    else if (state.view === "incidents") await loadIncidents();
    else if (state.view === "model") await loadModel();
  } catch (e) { console.warn(e); }
}

async function tick() {
  try {
    const s = await api("/api/status");
    if (state.view === "overview") state.incidents = await api("/api/incidents?limit=5");
    renderStatus(s);
    if (state.view !== "overview" && state.view !== "model") await refreshView();
  } catch (e) {
    if (!DEMO) {            // no API reachable: fall back to the bundled snapshot
      DEMO = true;
      return tick();
    }
    $("#erp-name").textContent = "No data: start the API or add a demo snapshot.";
  }
  if (!DEMO) setTimeout(tick, POLL_MS);
}
tick();
