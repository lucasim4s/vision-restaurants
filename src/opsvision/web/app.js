"use strict";
// Painel local: replay sincronizado com o vídeo ou estado ao vivo (SSE). Sem dependências externas.

const $ = (id) => document.getElementById(id);
const COLORS = {};
for (const k of ["free", "occupied", "needs_cleaning", "unknown", "customer", "staff"]) {
  COLORS[k] = getComputedStyle(document.documentElement).getPropertyValue(`--${k}`).trim();
}
const STATE_LABEL = { free: "Livre", occupied: "Ocupada", needs_cleaning: "Aguardando limpeza", unknown: "Não observada" };
const KIND_LABEL = {
  session_started: "Mesa ocupada", session_ended: "Clientes saíram", staff_visit: "Visita de funcionário",
  first_service: "1º atendimento", delivery: "Entrega (estimada)", table_cleaned: "Mesa limpa",
  counter_visit: "Cliente no caixa", alert: "Alerta", source_gap: "Falha no vídeo", table_initialized: "Mesa observada",
};

const S = {
  runId: null, run: null, zones: [], profile: null, events: [], metrics: null, snapshot: null, fresh: false,
  tracks: [], live: false, stream: null, editing: false, editZones: [], draft: null, drag: null,
};

// ------------------------------------------------------------------ util
function fmtTime(sec) {
  if (sec == null || !isFinite(sec)) return "—";
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}
async function api(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = res.statusText;
    try { const body = await res.json(); detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail); } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}
function centroid(poly) {
  return [poly.reduce((a, p) => a + p[0], 0) / poly.length, poly.reduce((a, p) => a + p[1], 0) / poly.length];
}

// Eventos podem ser registrados com horário retroativo (ex.: início de sessão confirmado depois),
// então a ordem de chegada (id) não é a ordem no tempo do vídeo.
function sortEvents(list) { return list.sort((a, b) => a.t - b.t || a.id - b.id); }

// ------------------------------------------------------------------ carregamento
async function loadRuns() {
  const runs = await api("/api/runs");
  const select = $("run-select");
  select.replaceChildren(...runs.map((r) =>
    el("option", { value: r.id }, `${r.source_name} · ${r.started_at.replace("T", " ").slice(0, 16)} · ${r.status}`)));
  if (!runs.length) {
    select.append(el("option", { value: "" }, "nenhuma execução ainda"));
    $("status-pill").textContent = "sem dados";
    return;
  }
  await loadRun(runs[0].id);
}

async function loadRun(runId) {
  if (S.stream) { S.stream.close(); S.stream = null; }
  S.runId = runId;
  const state = await api(`/api/state?run_id=${encodeURIComponent(runId)}`);
  S.run = state.run; S.zones = state.zones; S.profile = state.profile;
  S.snapshot = state.snapshot; S.fresh = state.fresh;
  S.live = state.run.status === "running";
  S.events = sortEvents(await api(`/api/events?run_id=${encodeURIComponent(runId)}&limit=5000`));
  S.metrics = await api(`/api/metrics?run_id=${encodeURIComponent(runId)}`);
  S.tracks = [];
  if (state.run.has_tracks && !S.live) {
    const text = await (await fetch(`/api/runs/${encodeURIComponent(runId)}/tracks`)).text();
    S.tracks = text.split("\n").filter(Boolean).map((l) => JSON.parse(l));
  }
  const video = $("video");
  $("stage-empty").hidden = state.run.has_video;
  if (state.run.has_video) {
    video.hidden = false;
    video.src = `/api/runs/${encodeURIComponent(runId)}/video`;
  } else {
    video.hidden = true;
    video.removeAttribute("src");
  }
  if (S.live) startStream();
  renderAll();
}

function startStream() {
  const last = S.events.reduce((max, e) => Math.max(max, e.id), 0);
  const source = new EventSource(`/api/stream?run_id=${encodeURIComponent(S.runId)}&after_id=${last}`);
  S.stream = source;
  source.onmessage = async (msg) => {
    const data = JSON.parse(msg.data);
    S.snapshot = data.state.snapshot; S.fresh = data.state.fresh; S.run = data.state.run;
    if (data.events.length) {
      S.events = sortEvents(S.events.concat(data.events));
      S.metrics = await api(`/api/metrics?run_id=${encodeURIComponent(S.runId)}`);
    }
    renderAll();
  };
  source.addEventListener("end", () => { source.close(); S.live = false; loadRun(S.runId); });
  source.onerror = () => { S.fresh = false; renderStatus(); };
}

// ------------------------------------------------------------------ estado no instante do vídeo
function currentTime() {
  const video = $("video");
  if (!S.live && S.run && S.run.has_video && video.readyState > 0) return video.currentTime;
  return S.snapshot ? S.snapshot.t : (S.run ? S.run.media_seconds : 0);
}

function tablesAt(t) {
  if (S.live && S.snapshot) {
    const map = {};
    for (const tb of S.snapshot.tables) map[tb.id] = tb;
    return map;
  }
  // Replay: reconstrói o estado de cada mesa a partir dos eventos até o instante t
  const map = {};
  for (const z of S.zones.filter((z) => z.kind === "table")) {
    map[z.id] = { id: z.id, state: "unknown", since: 0, sessionStart: null, firstService: false, censored: false };
  }
  for (const e of S.events) {
    if (e.t > t) break; // S.events está ordenado por t
    const tb = map[e.table_id];
    if (!tb) continue;
    if (e.kind === "session_started") Object.assign(tb, { state: "occupied", since: e.t, sessionStart: e.t, firstService: false, censored: !!e.details.censored });
    else if (e.kind === "session_ended") Object.assign(tb, { state: "needs_cleaning", since: e.t, sessionStart: null });
    else if (e.kind === "table_cleaned" || (e.kind === "table_initialized" && e.details.state === "free")) Object.assign(tb, { state: "free", since: e.t });
    else if (e.kind === "first_service") tb.firstService = true;
  }
  for (const tb of Object.values(map)) {
    tb.state_seconds = t - tb.since;
    tb.seated_seconds = tb.sessionStart != null && !tb.censored ? t - tb.sessionStart : null;
    tb.waiting_service_seconds = tb.state === "occupied" && !tb.firstService && !tb.censored ? tb.seated_seconds : null;
  }
  return map;
}

function trackAt(t) {
  const arr = S.tracks;
  if (!arr.length) return null;
  let lo = 0, hi = arr.length - 1;
  if (t < arr[0].t) return null;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (arr[mid].t <= t) lo = mid; else hi = mid - 1;
  }
  return t - arr[lo].t <= 2 ? arr[lo] : null;
}

// ------------------------------------------------------------------ desenho
function stageRect() {
  // Área real da imagem dentro do palco (o vídeo usa object-fit: contain)
  const stage = $("stage");
  const W = stage.clientWidth, H = stage.clientHeight;
  const video = $("video");
  const vw = video.videoWidth || 16, vh = video.videoHeight || 9;
  const scale = Math.min(W / vw, H / vh);
  const w = vw * scale, h = vh * scale;
  return { x: (W - w) / 2, y: (H - h) / 2, w, h, W, H };
}

function drawOverlay() {
  const canvas = $("overlay");
  const dpr = window.devicePixelRatio || 1;
  const r = stageRect();
  canvas.width = Math.round(r.W * dpr);
  canvas.height = Math.round(r.H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, r.W, r.H);
  const P = ([x, y]) => [r.x + x * r.w, r.y + y * r.h];
  const t = currentTime();
  const tables = tablesAt(t);
  const zones = S.editing ? S.editZones : S.zones;

  if ($("show-zones").checked || S.editing) {
    for (const z of zones) {
      const state = z.kind === "table" ? (tables[z.id] ? tables[z.id].state : "unknown") : null;
      const color = state ? COLORS[state] : (z.kind === "staff_only" ? COLORS.staff : z.kind === "counter" ? COLORS.customer : COLORS.unknown);
      ctx.beginPath();
      z.polygon.forEach((p, i) => { const [x, y] = P(p); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.closePath();
      ctx.fillStyle = color + "33"; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = color; ctx.setLineDash(z.kind === "table" ? [] : [6, 4]); ctx.stroke();
      ctx.setLineDash([]);
      const [cx, cy] = P(centroid(z.polygon));
      const label = z.kind === "table" && tables[z.id] && tables[z.id].state === "occupied" && tables[z.id].seated_seconds != null
        ? `${z.id} · ${fmtTime(tables[z.id].seated_seconds)}` : z.id;
      ctx.font = "600 12px system-ui, sans-serif";
      const w = ctx.measureText(label).width + 10;
      ctx.fillStyle = "rgba(0,0,0,.65)"; ctx.fillRect(cx - w / 2, cy - 9, w, 18);
      ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(label, cx, cy);
      if (S.editing) {
        for (const p of z.polygon) { const [x, y] = P(p); ctx.fillStyle = "#fff"; ctx.fillRect(x - 4, y - 4, 8, 8); }
      }
    }
    if (S.draft) {
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.beginPath();
      S.draft.polygon.forEach((p, i) => { const [x, y] = P(p); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.stroke();
      for (const p of S.draft.polygon) { const [x, y] = P(p); ctx.fillStyle = "#fff"; ctx.fillRect(x - 4, y - 4, 8, 8); }
    }
  }

  if ($("show-boxes").checked && !S.editing) {
    const frame = trackAt(t);
    if (frame) {
      ctx.lineWidth = 2; ctx.font = "11px system-ui, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
      for (const [id, role, x1, y1, x2, y2] of frame.p) {
        const color = role === "s" ? COLORS.staff : COLORS.customer;
        const [a, b] = P([x1, y1]), [c, d] = P([x2, y2]);
        ctx.strokeStyle = color; ctx.strokeRect(a, b, c - a, d - b);
        ctx.fillStyle = color; ctx.fillText(`${role === "s" ? "F" : "C"}${id ?? "?"}`, a + 2, b - 2);
      }
      ctx.strokeStyle = "#f2f2f2"; ctx.setLineDash([3, 3]);
      for (const [, x1, y1, x2, y2] of frame.o) {
        const [a, b] = P([x1, y1]), [c, d] = P([x2, y2]);
        ctx.strokeRect(a, b, c - a, d - b);
      }
      ctx.setLineDash([]);
    }
  }
}

// ------------------------------------------------------------------ painéis
function renderStatus() {
  const pill = $("status-pill");
  if (!S.run) return;
  if (S.live) { pill.textContent = S.fresh ? "ao vivo" : "atrasado"; pill.className = "pill " + (S.fresh ? "live" : "stale"); }
  else { pill.textContent = { completed: "replay", stopped: "interrompida", failed: "falhou" }[S.run.status] || S.run.status; pill.className = "pill"; }
  $("clock").textContent = fmtTime(currentTime());
}

function kpi(label, value, sub, stat) {
  const tag = stat && stat.confiabilidade === "estimado" ? el("span", { class: "tag" }, "estimado") : "";
  return el("div", { class: "kpi" }, el("div", { class: "label" }, label, tag), el("div", { class: "value" }, value), el("div", { class: "sub" }, sub || ""));
}

function renderKpis() {
  const m = S.metrics;
  const box = $("kpis");
  if (!m) { box.replaceChildren(); return; }
  const tables = Object.values(tablesAt(currentTime()));
  const occupiedNow = tables.filter((t) => t.state === "occupied").length;
  const med = (s) => (s && s.n ? fmtTime(s.mediana) : "—");
  const n = (s) => (s && s.n ? `mediana · n=${s.n}` : "sem medições");
  box.replaceChildren(
    kpi("Ocupadas agora", `${occupiedNow}/${tables.length}`, `taxa no período: ${Math.round(m.taxa_ocupacao * 100)}%`),
    kpi("Rotatividade", m.rotatividade_por_mesa_hora ?? "—", "sessões por mesa/hora"),
    kpi("Espera 1º atendimento", med(m.espera_1o_atendimento_segundos), n(m.espera_1o_atendimento_segundos), m.espera_1o_atendimento_segundos),
    kpi("Permanência", med(m.permanencia_segundos), n(m.permanencia_segundos), m.permanencia_segundos),
    kpi("Sentar → entrega", med(m.sentar_ate_entrega_segundos), n(m.sentar_ate_entrega_segundos), m.sentar_ate_entrega_segundos),
    kpi("Limpeza", med(m.limpeza_segundos), n(m.limpeza_segundos), m.limpeza_segundos),
    kpi("Tempo no caixa", med(m.tempo_no_caixa_segundos), n(m.tempo_no_caixa_segundos), m.tempo_no_caixa_segundos),
    kpi("Alertas", Object.values(m.alertas).reduce((a, b) => a + b, 0), Object.entries(m.alertas).map(([k, v]) => `${k.replace("_", " ")}: ${v}`).join(" · ")),
  );
  $("kpi-note").textContent = `${m.sessoes.total} sessões · ${fmtTime(m.observado_segundos)} observados`;
}

async function sendClean(tableId) {
  try {
    await api(`/api/runs/${encodeURIComponent(S.runId)}/commands`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "clean", table_id: tableId }),
    });
  } catch (error) { alert(`Não foi possível confirmar: ${error.message}`); }
}

function renderTables() {
  const t = currentTime();
  const tables = Object.values(tablesAt(t)).sort((a, b) => a.id.localeCompare(b.id, "pt-BR", { numeric: true }));
  const items = tables.map((tb) => {
    const waiting = tb.waiting_service_seconds;
    let meta = STATE_LABEL[tb.state] || tb.state;
    if (tb.state === "occupied") meta += tb.censored ? " · já ocupada no início" : waiting != null ? " · aguardando atendimento" : " · atendida";
    if (S.live && tb.customers != null) meta += ` · ${tb.customers} cliente(s)`;
    const timer = tb.state === "occupied" && tb.seated_seconds != null ? fmtTime(tb.seated_seconds)
      : tb.state === "unknown" ? "—" : fmtTime(tb.state_seconds);
    const right = [el("div", { class: "timer" }, timer)];
    if (S.live && S.fresh && tb.state === "needs_cleaning") {
      right.push(el("button", { class: "btn small", type: "button", onclick: () => sendClean(tb.id) }, "Confirmar limpeza"));
    }
    const alertClass = waiting != null && S.run && waiting > 300 ? "alert" : "";
    return el("li", { class: alertClass },
      el("span", { class: "dot", style: `background:${COLORS[tb.state] || COLORS.unknown}` }),
      el("div", {}, el("div", { class: "name" }, tb.id), el("div", { class: "meta" }, meta)),
      el("div", {}, ...right));
  });
  $("tables").replaceChildren(...items);
  $("tables-note").textContent = S.live ? "estado atual" : "estado no instante do vídeo";
}

function describe(e) {
  const d = e.details || {};
  const parts = [];
  if (d.wait_seconds != null) parts.push(`espera ${fmtTime(d.wait_seconds)}`);
  if (d.duration_seconds != null) parts.push(`duração ${fmtTime(d.duration_seconds)}`);
  if (d.seat_to_delivery_seconds != null) parts.push(`sentar→entrega ${fmtTime(d.seat_to_delivery_seconds)}`);
  if (d.order_to_delivery_seconds != null) parts.push(`pedido→entrega ${fmtTime(d.order_to_delivery_seconds)}`);
  if (d.cleaning_seconds != null) parts.push(`limpeza ${fmtTime(d.cleaning_seconds)}`);
  if (d.rule) parts.push(d.rule);
  if (d.type) parts.push(d.type.replace(/_/g, " "));
  if (d.people) parts.push(`${d.people} pessoa(s)`);
  if (d.censored) parts.push("já ocupada no início (horário de chegada desconhecido)");
  if (d.source === "manual") parts.push("confirmação manual");
  return parts.join(" · ");
}

function renderEvents() {
  const filter = $("event-filter").value;
  const allowed = filter ? new Set(filter.split(",")) : null;
  const t = currentTime();
  const rows = S.events.filter((e) => !allowed || allowed.has(e.kind)).slice(-500).reverse().map((e) =>
    el("tr", { class: !S.live && e.t > t ? "future" : "" },
      el("td", {}, fmtTime(e.t)), el("td", {}, KIND_LABEL[e.kind] || e.kind), el("td", {}, e.table_id || (e.details.zone_id ?? "—")),
      el("td", {}, `${Math.round(e.confidence * 100)}%`), el("td", { class: "details" }, describe(e))));
  $("events").replaceChildren(...rows);
}

function renderAll() { renderStatus(); renderKpis(); renderTables(); renderEvents(); drawOverlay(); }

// ------------------------------------------------------------------ editor de zonas
function toNorm(evt) {
  const r = stageRect();
  const rect = $("overlay").getBoundingClientRect();
  const x = (evt.clientX - rect.left - r.x) / r.w, y = (evt.clientY - rect.top - r.y) / r.h;
  return [Math.min(1, Math.max(0, +x.toFixed(4))), Math.min(1, Math.max(0, +y.toFixed(4)))];
}
function msg(text, error = false) { const m = $("editor-msg"); m.textContent = text; m.className = "msg" + (error ? " error" : ""); }

function renderZoneList() {
  $("zone-list").replaceChildren(...S.editZones.map((z, i) =>
    el("li", {}, `${z.id} (${z.kind})`, el("button", { class: "btn small", type: "button", title: "remover",
      onclick: () => { S.editZones.splice(i, 1); renderZoneList(); drawOverlay(); } }, "×"))));
}

async function toggleEditor() {
  S.editing = !S.editing;
  $("editor").hidden = !S.editing;
  $("stage").classList.toggle("editing", S.editing);
  $("edit-toggle").textContent = S.editing ? "Fechar editor" : "Editar zonas";
  if (S.editing) {
    try {
      S.config = await api("/api/config");
      S.editZones = S.config.zones.map((z) => ({ ...z, polygon: z.polygon.map((p) => [...p]) }));
      msg("");
    } catch (error) { msg(`Não foi possível carregar a configuração: ${error.message}`, true); }
    $("video").pause();
    renderZoneList();
  }
  S.draft = null; $("zone-finish").disabled = true;
  drawOverlay();
}

function nearestVertex(pt) {
  const r = stageRect();
  let best = null;
  S.editZones.forEach((z, zi) => z.polygon.forEach((p, pi) => {
    const dx = (p[0] - pt[0]) * r.w, dy = (p[1] - pt[1]) * r.h;
    const d = Math.hypot(dx, dy);
    if (d < 10 && (!best || d < best.d)) best = { zi, pi, d };
  }));
  return best;
}

function setupEditor() {
  const canvas = $("overlay");
  canvas.addEventListener("mousedown", (evt) => {
    if (!S.editing) return;
    const pt = toNorm(evt);
    if (S.draft) { S.draft.polygon.push(pt); $("zone-finish").disabled = S.draft.polygon.length < 3; drawOverlay(); return; }
    S.drag = nearestVertex(pt);
  });
  canvas.addEventListener("mousemove", (evt) => {
    if (!S.editing || !S.drag) return;
    S.editZones[S.drag.zi].polygon[S.drag.pi] = toNorm(evt);
    drawOverlay();
  });
  window.addEventListener("mouseup", () => { S.drag = null; });
  $("zone-new").addEventListener("click", () => {
    const id = $("zone-id").value.trim();
    if (!/^[A-Za-z0-9_-]{1,40}$/.test(id)) return msg("Use um id com letras, números, _ ou - (ex.: mesa_5).", true);
    if (S.editZones.some((z) => z.id === id)) return msg("Já existe uma zona com esse id.", true);
    S.draft = { id, kind: $("zone-kind").value, polygon: [] };
    msg("Clique os vértices em ordem ao redor da área (mesa: inclua as cadeiras).");
  });
  $("zone-finish").addEventListener("click", () => {
    if (!S.draft || S.draft.polygon.length < 3) return;
    S.editZones.push(S.draft); S.draft = null; $("zone-finish").disabled = true; $("zone-id").value = "";
    renderZoneList(); drawOverlay(); msg("Zona adicionada. Salve para gravar no YAML.");
  });
  $("zone-save").addEventListener("click", async () => {
    try {
      const body = { ...S.config, zones: S.editZones };
      const res = await api("/api/config", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      msg(`Salvo. ${res.note}.`);
    } catch (error) { msg(`Não salvou: ${error.message}`, true); }
  });
}

// ------------------------------------------------------------------ início
function init() {
  $("run-select").addEventListener("change", (e) => e.target.value && loadRun(e.target.value));
  $("event-filter").addEventListener("change", renderEvents);
  $("show-boxes").addEventListener("change", drawOverlay);
  $("show-zones").addEventListener("change", drawOverlay);
  $("edit-toggle").addEventListener("click", toggleEditor);
  const video = $("video");
  let last = -1;
  const tick = () => {
    const t = currentTime();
    if (Math.abs(t - last) > 0.05) { last = t; renderStatus(); drawOverlay(); renderTables(); }
    requestAnimationFrame(tick);
  };
  video.addEventListener("loadedmetadata", renderAll);
  video.addEventListener("seeked", () => { renderEvents(); renderKpis(); });
  video.addEventListener("pause", renderEvents);
  window.addEventListener("resize", drawOverlay);
  setupEditor();
  requestAnimationFrame(tick);
  loadRuns().catch((error) => { $("status-pill").textContent = "erro"; console.error(error); });
}
init();
