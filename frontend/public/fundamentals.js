"use strict";
const state = { items: [], groups: [], detail: {}, selected: null, token: "" };
const $ = id => document.getElementById(id);
const GROUPS_PAGE_KEY = "fundamentals";

async function savedToken() {
  return new Promise(resolve => {
    const req = indexedDB.open("cross-monitor", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("kv");
    req.onerror = () => resolve("");
    req.onsuccess = () => {
      const db = req.result;
      const get = db.transaction("kv").objectStore("kv").get("token");
      get.onsuccess = () => { resolve(get.result || ""); db.close(); };
      get.onerror = () => { resolve(""); db.close(); };
    };
  });
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", "X-Auth-Token": state.token, ...(options.headers || {}) },
  });
  if (res.status === 401) throw new Error("Abre Cross Monitor para iniciar sesión y vuelve a esta página.");
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`);
  if (res.status === 204) return null;
  return res.json();
}
const watchlistApi = (path, options) => api(`/api/watchlist${path}`, options);

async function load(force = false) {
  $("update").disabled = true;
  $("fund-status").textContent = "Consultando watchlist…";
  try {
    const [data, groups] = await Promise.all([api("/api/watchlist"), WatchlistGroups.list(watchlistApi)]);
    state.items = data.tickers;
    state.groups = groups;
    if (!state.items.some(t => t.ticker === state.selected)) {
      const saved = SelectedTicker.get();
      state.selected = (saved && state.items.find(t => t.ticker === saved && !t.error)?.ticker) || state.items.find(t => !t.error)?.ticker || null;
    }
    $("fund-status").textContent = `${state.items.length} activos en tu watchlist`;
    $("consulted").textContent = `Consulta: ${new Date().toLocaleTimeString()}`;
    renderList();
    if (state.selected) await selectTicker(state.selected, force);
  } catch(e) {
    $("fund-status").textContent = e.message;
  } finally { $("update").disabled = false; }
}

function buildFundItem(t) {
  // Es un <div>, no un <button>: necesita anidar el botón "×" de eliminar, y
  // un <button> no puede contener otro <button>.
  const item = document.createElement("div"); item.className = `fund-item${state.selected === t.ticker ? " selected" : ""}`;
  const name = document.createElement("strong"); name.textContent = t.ticker;
  const right = document.createElement("span"); right.className = "fund-item-right";
  const price = document.createElement("span"); price.textContent = t.price != null ? t.price.toFixed(2) : "";
  const picker = WatchlistGroups.renderPicker(state.groups, t.group, (value) => assignTickerGroup(t.ticker, value));
  const chg = dayChange(t.change_pct);
  if (chg) right.append(chg);
  right.append(price, picker, WatchlistEdit.renderRemoveButton(() => removeTicker(t.ticker)));
  item.append(name, right);
  const select = () => { MobileDetail.open(); selectTicker(t.ticker, false); };   // en el teléfono abre la ficha
  item.addEventListener("click", select);
  WatchlistEdit.makeFocusable(item, select);
  return item;
}
async function removeTicker(ticker) {
  try {
    await watchlistApi(`/${encodeURIComponent(ticker)}`, { method: "DELETE" });
    state.items = state.items.filter(t => t.ticker !== ticker);
    const wasSelected = state.selected === ticker;
    if (wasSelected) {
      state.selected = state.items.find(t => !t.error)?.ticker || null;
      if (state.selected) SelectedTicker.set(state.selected); else SelectedTicker.clear();
    }
    renderList();
    if (wasSelected) {
      if (state.selected) await selectTicker(state.selected, false);
      else $("fund-detail").innerHTML = '<div class="empty">Selecciona un activo para ver su análisis fundamental.</div>';
    }
  } catch(e) { $("fund-status").textContent = `No se pudo eliminar ${ticker}: ${e.message}`; }
}

async function assignTickerGroup(ticker, value) {
  if (value === "__new__") {
    const name = await WatchlistGroups.promptText("Nombre del nuevo grupo:");
    if (!name) { renderList(); return; }
    try {
      state.groups = await WatchlistGroups.create(watchlistApi, name);
      value = name;
    } catch(e) { $("fund-status").textContent = e.message; renderList(); return; }
  }
  try {
    await WatchlistGroups.setTickerGroup(watchlistApi, ticker, value || null);
    const item = state.items.find(t => t.ticker === ticker);
    if (item) item.group = value || null;
    renderList();
  } catch(e) { $("fund-status").textContent = e.message; }
}

async function renameGroupPrompt(name) {
  const next = await WatchlistGroups.promptText("Nuevo nombre del grupo:", name);
  if (!next || next === name) return;
  try {
    state.groups = await WatchlistGroups.rename(watchlistApi, name, next);
    for (const t of state.items) if (t.group === name) t.group = next;
    renderList();
  } catch(e) { $("fund-status").textContent = e.message; }
}

async function deleteGroupPrompt(name) {
  if (!(await WatchlistGroups.confirmAction(`¿Eliminar el grupo "${name}"? Los tickers vuelven a "Sin categoría".`))) return;
  try {
    state.groups = await WatchlistGroups.remove(watchlistApi, name);
    for (const t of state.items) if (t.group === name) t.group = null;
    renderList();
  } catch(e) { $("fund-status").textContent = e.message; }
}

async function moveGroupBy(name, direction) {
  try {
    state.groups = await WatchlistGroups.move(watchlistApi, name, direction);
    renderList();
  } catch(e) { $("fund-status").textContent = e.message; }
}

async function createGroupPrompt() {
  const name = await WatchlistGroups.promptText("Nombre del nuevo grupo:");
  if (!name) return;
  try {
    state.groups = await WatchlistGroups.create(watchlistApi, name);
    renderList();
  } catch(e) { $("fund-status").textContent = e.message; }
}
$("fund-group-btn").onclick = createGroupPrompt;
WatchlistEdit.bindToggle($("fund-list"), $("edit-btn"));

function renderList() {
  const list = $("fund-list"); list.replaceChildren();
  if (!state.items.length && !state.groups.length) {
    const el = document.createElement("div"); el.className = "empty";
    el.textContent = "Agrega tickers desde Cross Monitor o el Radar."; list.append(el); return;
  }
  const sections = WatchlistGroups.bucket(state.items, state.groups);
  for (const section of sections) {
    // El bucket "Sin categoría" solo se muestra si tiene tickers -- no es un
    // grupo real, no tiene sentido un encabezado vacío para él. Un grupo real
    // sí se muestra aunque esté vacío: si no, apenas creado (o tras vaciarlo)
    // desaparecería y no habría forma de renombrarlo/eliminarlo.
    if (!section.items.length && !section.name) continue;
    if (!section.name && state.groups.length === 0) {
      for (const t of section.items) list.append(buildFundItem(t));
      continue;
    }
    const body = WatchlistGroups.renderSection(list, GROUPS_PAGE_KEY, section.name, section.items.length, {
      onMove: (dir) => moveGroupBy(section.name, dir),
      onRename: () => renameGroupPrompt(section.name),
      onDelete: () => deleteGroupPrompt(section.name),
    });
    if (!section.items.length) {
      const empty = document.createElement("div"); empty.className = "wg-empty";
      empty.textContent = "Sin tickers en este grupo todavía — asígnalos desde el selector de cada ticker.";
      body.append(empty);
    }
    for (const t of section.items) body.append(buildFundItem(t));
  }
}

// Las tres revisiones básicas (ganancias, deuda, caja): cada una con su dato. No hay
// nota ni veredicto -- pasar las tres solo dice que no hay una alarma evidente.
const CHECK_ICON = { ok: "✓", alert: "!", note: "i", unknown: "–" };
function renderChecks(container, checks) {
  const art = document.createElement("article"); art.className = `checks ${checks.level}`;
  const head = document.createElement("div"); head.className = "checks-head";
  const title = document.createElement("span"); title.className = "checks-title"; title.textContent = "Revisión básica";
  const verdict = document.createElement("strong"); verdict.className = "checks-verdict"; verdict.textContent = checks.label;
  head.append(title, verdict);
  const list = document.createElement("ul"); list.className = "checks-list";
  for (const item of checks.items) {
    const li = document.createElement("li"); li.className = `check ${item.state}`;
    const icon = document.createElement("i"); icon.textContent = CHECK_ICON[item.state] || "–"; icon.setAttribute("aria-hidden", "true");
    const name = document.createElement("b"); name.textContent = item.title;
    const text = document.createElement("span"); text.textContent = item.text;
    li.append(icon, name, text);
    list.append(li);
  }
  const foot = document.createElement("small"); foot.className = "checks-foot";
  foot.textContent = "Revisa solo tres cosas: si pierde dinero, si su deuda es extrema y si quema caja. No es una calificación de la empresa.";
  art.append(head, list, foot);
  container.append(art);
}

const mk = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const svgEl = (tag, attrs) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };
const signedPct = (v) => `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%`;

// Analistas: el recuento de recomendaciones en un anillo. Es lo que publican ellos (Yahoo),
// no una nota de esta app: casi siempre dicen "comprar".
const ANALYST_TONE = { "Comprar fuerte": "buy", "Comprar": "buy", "Mantener": "hold" };   // el resto: "sell"
function renderAnalysts(container, an) {
  const art = mk("article", "analysts");
  art.append(mk("span", "checks-title", "Analistas"));
  if (!an.count) art.append(mk("p", "analysts-line", "Sin cobertura de analistas."));
  else {
    const b = an.breakdown;
    const body = mk("div", "an-body");
    if (b) {
      // Tres arcos sobre un círculo de perímetro 100: compran, mantienen, venden.
      const parts = [["buy", b.strong_buy + b.buy], ["hold", b.hold], ["sell", b.sell + b.strong_sell]];
      const total = parts.reduce((s, p) => s + p[1], 0);
      const ring = mk("div", "an-ring");
      const svg = svgEl("svg", { viewBox: "0 0 40 40", "aria-hidden": "true" });
      let offset = 0;
      for (const [tone, n] of parts) {
        if (!n) continue;
        const share = n / total * 100;
        svg.append(svgEl("circle", { class: `an-arc ${tone}`, cx: 20, cy: 20, r: 15.9155, "stroke-dasharray": `${Math.max(share - (n < total ? 1 : 0), 0.5)} 100`, "stroke-dashoffset": -offset }));
        offset += share;
      }
      const center = mk("div", "an-center");
      center.append(mk("strong", null, String(an.count)), mk("span", null, an.count === 1 ? "analista" : "analistas"));
      ring.append(svg, center);
      body.append(ring);
      const side = mk("div", "an-side");
      side.append(mk("strong", `an-verdict ${ANALYST_TONE[an.label] || "sell"}`, an.label));
      const legend = mk("ul", "an-legend");
      const names = { buy: ["compra", "compran"], hold: ["mantiene", "mantienen"], sell: ["vende", "venden"] };
      for (const [tone, n] of parts) {
        const li = mk("li", tone);
        li.append(mk("i"), mk("b", null, String(n)), ` ${names[tone][n === 1 ? 0 : 1]}`);
        legend.append(li);
      }
      side.append(legend);
      body.append(side);
    } else {
      const side = mk("div", "an-side");
      side.append(mk("strong", `an-verdict ${ANALYST_TONE[an.label] || "sell"}`, an.label),
                  mk("p", "analysts-line", `${an.count} analista${an.count === 1 ? "" : "s"}`));
      body.append(side);
    }
    art.append(body);
  }
  art.append(mk("small", "checks-foot", "Referencia, no señal: los analistas casi siempre recomiendan comprar."));
  container.append(art);
}

// Guía de lectura: seis preguntas en orden, cada una respondida con los datos de la empresa
// (las arma el servidor, guia_lectura.py). No pone nota: señala por cuál empezar y deja la
// conclusión a quien lee.
function renderGuide(container, guide, ticker) {
  if (!guide || !guide.items || !guide.items.length) return;
  const art = mk("article", "guide");
  const head = mk("div", "guide-head");
  const cuantas = { 4: "Cuatro", 6: "Seis" }[guide.items.length] || String(guide.items.length);
  head.append(mk("span", "checks-title", "Guía de lectura"), mk("small", null, `${cuantas} preguntas, en este orden`));
  const list = mk("ol", "guide-list");
  for (const item of guide.items) {
    const foco = item.key === guide.focus;
    const li = mk("li", `guide-item lvl-${item.level}${foco ? " focus" : ""}`);
    const body = mk("div", "guide-body"), q = mk("div", "guide-q");
    q.append(mk("b", null, item.question));
    if (foco) { const tag = mk("span", "guide-tag", "Punto clave"); tag.title = "La pregunta con el dato más llamativo de esta empresa"; q.append(tag); }
    else if (item.level > 0) q.append(mk("span", "guide-tag soft", "Para mirar"));
    body.append(q, mk("p", "guide-a", item.reading));
    li.append(mk("span", "guide-n", String(item.n)), body);
    list.append(li);
  }
  art.append(head, list,
    mk("p", "guide-end", guide.closing || `Tu conclusión: «Creo que las ganancias de ${ticker} van a … porque …». Si no puedes completar el porqué, falta información, no otro indicador.`),
    mk("small", "checks-foot", (guide.focus ? `«Punto clave» marca la pregunta con el dato más llamativo de ${guide.closing ? "este fondo" : "esta empresa"}. ` : "")
      + "La guía ordena los datos de esta ficha con reglas fijas: no es una calificación ni una recomendación."));
  container.append(art);
}

// Ficha de un ETF o fondo: no tiene estados financieros propios, así que se muestra lo que
// lleva dentro (mayores posiciones y sectores), cuánto cuesta y cuánto ha rendido. Todo son
// datos que publica la gestora (vía Yahoo); pesos y rendimientos llegan como fracción.
function renderFund(panel, data) {
  const f = data.fund;
  const pct = (v, d = 2) => v == null ? "Sin dato" : `${(v * 100).toFixed(d)}%`;
  const dinero = (v) => v == null ? "Sin dato" : `${v >= 1e12 ? (v / 1e12).toFixed(2) + "T" : v >= 1e9 ? (v / 1e9).toFixed(1) + "B" : (v / 1e6).toFixed(0) + "M"} ${f.currency || ""}`.trim();
  const tiles = mk("section", "fund-tiles");
  const tile = (label, value, hint) => {
    const t = mk("article", "fund-tile");
    t.append(mk("span", null, label), mk("strong", null, value), mk("small", null, hint));
    tiles.append(t);
  };
  tile("Comisión anual", pct(f.expense_ratio), "Lo que cobra el fondo cada año");
  tile("Dividendo", pct(f.yield), "Lo que reparte al año sobre el precio");
  tile("P/E de la canasta", f.pe != null ? f.pe.toFixed(1) : "Sin dato", "Precio ÷ ganancias de lo que contiene");
  tile("Patrimonio", dinero(f.total_assets), "Dinero que administra el fondo");
  panel.append(tiles);

  const r = f.returns || {};
  const rend = mk("article", "fund-card fund-returns");
  rend.append(mk("span", "checks-title", "Rendimiento"));
  const fila = mk("div", "fr-row");
  for (const [label, v] of [["Este año", r.ytd], ["3 años, por año", r.three_year], ["5 años, por año", r.five_year]]) {
    const item = mk("div", "fr-item");
    item.append(mk("span", null, label), mk("strong", v == null ? null : v >= 0 ? "up" : "down", v == null ? "Sin dato" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%`));
    fila.append(item);
  }
  rend.append(fila, mk("small", "checks-foot", "Rendimiento pasado, con dividendos. No dice cuánto rendirá."));
  panel.append(rend);

  renderGuide(panel, data.guide, data.ticker);

  const cols = mk("div", "fund-cols");
  const enLista = new Set(state.items.map(t => t.ticker));
  const barra = (peso, mayor) => { const b = mk("span", "fh-bar"), i = mk("i"); i.style.width = `${Math.max(2, peso / mayor * 100)}%`; b.append(i); return b; };

  const pos = mk("article", "fund-card");
  pos.append(mk("span", "checks-title", "Sus 10 mayores posiciones"));
  const holdings = f.top_holdings || [];
  if (!holdings.length) pos.append(mk("p", "analysts-line", "Sin el detalle de posiciones."));
  else {
    const mayor = Math.max(...holdings.map(h => h.weight));
    const lista = mk("div", "fh-list");
    for (const h of holdings) {
      const tuya = enLista.has(h.symbol);
      const row = mk("div", `fh-row${tuya ? " in-list" : ""}`);
      row.append(mk("b", "fh-sym", h.symbol), mk("span", "fh-name", h.name || ""), barra(h.weight, mayor), mk("span", "fh-pct", pct(h.weight)));
      if (tuya) {
        row.title = "Está en tu lista: abrir su ficha";
        const abrir = () => selectTicker(h.symbol, false);
        row.addEventListener("click", abrir);
        WatchlistEdit.makeFocusable(row, abrir);
      }
      lista.append(row);
    }
    pos.append(lista, mk("small", "checks-foot", `Las 10 suman ${pct(f.top_weight, 1)} del fondo. En dorado, las que ya están en tu lista.`));
  }

  const sec = mk("article", "fund-card");
  sec.append(mk("span", "checks-title", "Reparto por sectores"));
  const sectores = f.sectors || [];
  if (!sectores.length) sec.append(mk("p", "analysts-line", "Sin el reparto por sectores."));
  else {
    const mayor = sectores[0].weight;
    const lista = mk("div", "fh-list");
    for (const s of sectores) {
      const row = mk("div", "fh-row sector");
      row.append(mk("span", "fh-name", s.name), barra(s.weight, mayor), mk("span", "fh-pct", pct(s.weight, 1)));
      lista.append(row);
    }
    sec.append(lista);
  }
  cols.append(pos, sec);
  panel.append(cols);
  panel.append(mk("p", "fund-asof", "Datos de la gestora publicados por Yahoo Finance. La composición se actualiza con retraso (suele ser la del último mes informado)."));
}

// Precio objetivo a 12 meses: el promedio, el más alto y el más bajo de los que publican los
// analistas, dibujados a continuación del último año de precio. La app no calcula ningún
// pronóstico: solo el porcentaje que separa cada objetivo del precio de hoy.
const priceHistory = {};   // ticker -> cierres del último año (o una promesa mientras llegan)
function yearOfCloses(ticker) {
  if (!priceHistory[ticker]) {
    priceHistory[ticker] = api(`/api/quotes/${encodeURIComponent(ticker)}/ohlc`)
      .then(d => d.bars.slice(-252).map(bar => bar.c))
      .catch(() => { delete priceHistory[ticker]; return []; });
  }
  return priceHistory[ticker];
}

function renderForecast(container, data) {
  const an = data.analysts, price = data.price;
  if (!an || an.target == null || !price) return;
  const art = mk("article", "forecast");
  const head = mk("div", "fc-head");
  const big = mk("div", "fc-big");
  const up = an.target >= price;
  big.append(mk("span", "checks-title", "Precio objetivo a 12 meses"),
             mk("strong", up ? "up" : "down", an.target.toFixed(2)),
             mk("span", `fc-upside ${up ? "up" : "down"}`, `${up ? "▲" : "▼"} ${signedPct(an.target / price - 1)} sobre ${price.toFixed(2)}`));
  head.append(big, mk("p", "fc-text", "Promedio de los precios objetivo que publican los analistas de Wall Street (fuente: Yahoo Finance). No es un cálculo ni un pronóstico de esta app."));
  art.append(head);

  const targets = [["Alto", an.target_high, "high"], ["Medio", an.target, "mean"], ["Bajo", an.target_low, "low"]].filter(t => t[1] != null);
  const chart = mk("div", "fc-chart"), plot = mk("div", "fc-plot");
  chart.append(plot);
  const xNow = 56;   // % del ancho donde cae «Hoy»: a la izquierda el último año, a la derecha los 12 meses
  const draw = (closes) => {
    plot.replaceChildren();
    const values = [...closes, price, ...targets.map(t => t[1])];
    let min = Math.min(...values), max = Math.max(...values);
    const margin = (max - min || max || 1) * 0.08; min -= margin; max += margin;
    const y = (v) => (max - v) / (max - min) * 100;
    const svg = svgEl("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none", "aria-hidden": "true" });
    for (let i = 0; i <= 3; i++) {
      const v = min + margin + (max - min - 2 * margin) * i / 3;
      svg.append(svgEl("line", { class: "fc-grid", x1: 0, x2: 100, y1: y(v), y2: y(v) }));
      const label = mk("span", "fc-y", v.toFixed(v >= 100 ? 0 : 2)); label.style.top = `${y(v)}%`;
      plot.append(label);
    }
    svg.append(svgEl("line", { class: "fc-now", x1: xNow, x2: xNow, y1: 0, y2: 100 }));
    if (closes.length > 1) {
      const pts = closes.map((c, i) => `${(i / (closes.length - 1) * xNow).toFixed(2)},${y(c).toFixed(2)}`);
      svg.append(svgEl("polyline", { class: "fc-past", points: `${pts.join(" ")} ${xNow},${y(price).toFixed(2)}` }));
    }
    for (const [, value, tone] of targets) svg.append(svgEl("line", { class: `fc-line ${tone}`, x1: xNow, y1: y(price), x2: 100, y2: y(value) }));
    plot.prepend(svg);
    const dot = mk("i", "fc-dot"); dot.style.left = `${xNow}%`; dot.style.top = `${y(price)}%`;
    plot.append(dot);
    // Etiquetas de los objetivos, a la derecha: si dos caen casi a la misma altura se separan.
    const alto = plot.clientHeight || 190, gap = 17 / alto * 100;
    const placed = targets.map(([name, value, tone]) => ({ name, value, tone, top: y(value) })).sort((a, b) => a.top - b.top);
    for (let i = 1; i < placed.length; i++) placed[i].top = Math.max(placed[i].top, placed[i - 1].top + gap);
    for (const t of placed) {
      const label = mk("span", `fc-target ${t.tone}`); label.style.top = `${t.top}%`;
      label.append(mk("b", null, t.name), ` ${t.value.toFixed(2)}`);
      plot.append(label);
    }
  };
  const axis = mk("div", "fc-axis");
  const hoy = mk("span", "fc-axis-now", "Hoy"); hoy.style.left = `${xNow}%`;
  axis.append(mk("span", null, "−12 meses"), hoy, mk("span", "fc-axis-end", "+12 meses"));
  chart.append(axis);
  art.append(chart);

  const stats = mk("div", "fc-stats");
  for (const [name, value, tone] of [["Objetivo más alto", an.target_high, "high"], ["Objetivo promedio", an.target, "mean"], ["Objetivo más bajo", an.target_low, "low"]]) {
    if (value == null) continue;
    const item = mk("div", `fc-stat ${tone}`);
    item.append(mk("span", null, name), mk("strong", null, value.toFixed(2)), mk("small", null, signedPct(value / price - 1)));
    stats.append(item);
  }
  art.append(stats, mk("small", "checks-foot", "Referencia, no señal: los objetivos se actualizan con retraso y suelen quedar por encima del precio."));
  container.append(art);
  draw([]);
  const ticker = data.ticker;
  Promise.resolve(yearOfCloses(ticker)).then(closes => { if (art.isConnected && closes.length) draw(closes); });
}

async function selectTicker(ticker, force) {
  state.selected = ticker;
  SelectedTicker.set(ticker);
  renderList();
  if (!MobileDetail.visible()) return;   // en el teléfono, con la lista a la vista, no se pide la ficha
  const panel = $("fund-detail"); panel.replaceChildren();
  const loading = document.createElement("div"); loading.className = "empty"; loading.textContent = `Cargando ${ticker}…`; panel.append(loading);
  if (force) delete priceHistory[ticker];   // «Actualizar» también vuelve a pedir el año de precio
  try {
    const data = await api(`/api/fundamentals/${encodeURIComponent(ticker)}${force ? "?refresh=true" : ""}`);
    state.detail[ticker] = data;
    if (state.selected !== ticker) return;
    renderDetail(data);
  } catch(e) {
    if (state.selected !== ticker) return;
    panel.replaceChildren();
    const err = document.createElement("div"); err.className = "empty"; err.textContent = `No se pudo cargar ${ticker}: ${e.message}`; panel.append(err);
  }
}

const SVG_NS = "http://www.w3.org/2000/svg";
// Campos donde bajar es la dirección favorable (menor deuda = mejor).
const INVERT_TREND_FIELDS = new Set(["debtToEquity"]);

// Mini-tendencia inline (sin librerías): normaliza los valores a un polyline
// dentro de un viewBox fijo. El color sale de si la dirección es favorable,
// no de si sube o baja en sí -- para la mayoría de los campos subir es bueno
// (ingresos, márgenes, ROE), pero para deuda/patrimonio bajar es lo bueno
// (`invert=true` lo marca explícitamente, no lo adivina el gráfico).
function buildSparkline(values, invert = false) {
  if (!values || values.length < 2) return null;
  const w = 56, h = 18, pad = 2;
  const min = Math.min(...values), max = Math.max(...values);
  const range = (max - min) || Math.abs(max) || 1;
  const stepX = (w - pad * 2) / (values.length - 1);
  const points = values.map((v, i) => {
    const x = pad + i * stepX;
    const y = h - pad - ((v - min) / range) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const rose = values[values.length - 1] >= values[0];
  const favorable = invert ? !rose : rose;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("class", `fm-sparkline ${favorable ? "up" : "down"}`);
  svg.setAttribute("preserveAspectRatio", "none");
  const poly = document.createElementNS(SVG_NS, "polyline");
  poly.setAttribute("points", points.join(" "));
  poly.setAttribute("fill", "none");
  poly.setAttribute("stroke", "currentColor");
  poly.setAttribute("stroke-width", "1.5");
  poly.setAttribute("stroke-linecap", "round");
  poly.setAttribute("stroke-linejoin", "round");
  svg.append(poly);
  return svg;
}

function renderDetail(data) {
  const panel = $("fund-detail"); panel.replaceChildren();
  if (data.error) {
    const err = document.createElement("div"); err.className = "empty"; err.textContent = data.error; panel.append(err); return;
  }
  const head = document.createElement("div"); head.className = "fund-detail-head";
  const h2 = document.createElement("h2"); h2.textContent = data.ticker;
  const sub = document.createElement("span");
  sub.textContent = (data.fund ? [data.fund.name, data.fund.category] : [data.sector, data.industry]).filter(Boolean).join(" · ") || data.quote_type;
  head.append(h2, sub); panel.append(head);
  // De cuándo es lo que se ve: el resumen (precio, ratios, analistas) se renueva con el
  // mercado; los estados financieros, una vez al día.
  const cuando = (iso) => iso ? new Date(iso).toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : null;
  const partes = [["Precio, ratios y analistas", cuando(data.as_of && data.as_of.info)],
                  ["Estados financieros", cuando(data.as_of && data.as_of.estados)],
                  ["Composición del fondo", cuando(data.as_of && data.as_of.fondo)]].filter(p => p[1]);
  if (partes.length) {
    const asOf = document.createElement("p"); asOf.className = "fund-asof";
    asOf.textContent = "Consultado · " + partes.map(p => `${p[0]}: ${p[1]}`).join(" · ");
    panel.append(asOf);
  }

  if (data.is_fund && data.fund) { renderFund(panel, data); return; }
  if (data.is_fund) {
    const note = document.createElement("div"); note.className = "empty";
    note.textContent = `${data.ticker} es un ${data.quote_type === "ETF" ? "ETF" : "fondo"}, no una empresa — el análisis fundamental no aplica.`;
    panel.append(note); return;
  }

  const summary = document.createElement("section"); summary.className = "fund-summary";
  if (data.checks) renderChecks(summary, data.checks);
  if (data.analysts) renderAnalysts(summary, data.analysts);
  panel.append(summary);
  renderGuide(panel, data.guide, data.ticker);
  renderForecast(panel, data);

  const blocksWrap = document.createElement("div"); blocksWrap.className = "fund-blocks";
  for (const block of data.blocks) {
    const section = document.createElement("div"); section.className = "fund-block";
    const head = document.createElement("button"); head.type = "button"; head.className = "fund-block-head";
    const h3 = document.createElement("h3"); h3.textContent = block.title;
    const headCaret = document.createElement("span"); headCaret.className = "fm-caret"; headCaret.textContent = "▾"; headCaret.title = "Mostrar/ocultar todas las explicaciones";
    head.append(h3, headCaret);
    const list = document.createElement("div"); list.className = "fm-list";
    const rows = [];
    for (const m of block.metrics) {
      const row = document.createElement("div"); row.className = `fm-row status-${m.status}`;
      const main = document.createElement("button"); main.type = "button"; main.className = "fm-row-main";
      const label = document.createElement("span"); label.className = "fm-label"; label.textContent = m.label;
      const value = document.createElement("strong"); value.className = "fm-value"; value.textContent = m.display;
      const caret = document.createElement("span"); caret.className = "fm-caret"; caret.textContent = "▾"; caret.title = "Cómo leer esto";
      const sparkline = buildSparkline(m.trend, INVERT_TREND_FIELDS.has(m.key));
      main.append(label);
      if (m.compare) {
        // Único dato comparativo: promedio histórico del P/E y cuánto se aleja el de hoy.
        const d = Math.round(m.compare.diff_pct) || 0;   // "|| 0" evita el "-0%" de un -0,3
        const cmp = document.createElement("span");
        const ok = m.compare.reliable !== false;
        // Mismo criterio que el color de la fila (lo decide el servidor, `level`): claramente
        // bajo o alto frente a su promedio comparable; si no, sin color.
        cmp.className = `fm-compare ${!ok ? "weak" : m.compare.level === "high" ? "high" : m.compare.level === "low" ? "low" : ""}`;
        const yrs = Math.max(1, Math.round(m.compare.years));
        cmp.textContent = `prom. ${yrs} año${yrs === 1 ? "" : "s"} ${m.compare.average.toFixed(1)} · ${d >= 0 ? "+" : ""}${d.toFixed(0)}%${ok ? "" : " *"}`;
        const fuente = /SEC/.test(m.compare.source || "")
          ? "ganancias anuales de Yahoo y de los informes presentados a la SEC"
          : "Yahoo no entrega más historia de ganancias, o la anterior no es comparable";
        cmp.title = `Promedio del P/E en los últimos ${m.compare.years} años (${fuente}). Hoy está ${Math.abs(d).toFixed(0)}% ${d >= 0 ? "por encima" : "por debajo"}: más ${d >= 0 ? "caro" : "barato"} que en ese período, no necesariamente ${d >= 0 ? "caro" : "barato"}.`
          + (ok ? "" : " * Poco comparable: las ganancias por acción cambiaron muy rápido (subieron o cayeron) o hubo meses con ganancias casi nulas que disparan el promedio.");
        main.append(cmp);
      }
      main.append(value);
      if (sparkline) main.append(sparkline);
      main.append(caret);
      const explain = document.createElement("div"); explain.className = "fm-explain hidden"; explain.textContent = m.explanation;
      main.onclick = () => row.classList.toggle("expanded") ? explain.classList.remove("hidden") : explain.classList.add("hidden");
      row.append(main, explain);
      list.append(row);
      rows.push(row);
    }
    head.onclick = () => {
      const opening = !head.classList.contains("expanded");
      head.classList.toggle("expanded", opening);
      for (const row of rows) {
        row.classList.toggle("expanded", opening);
        row.querySelector(".fm-explain").classList.toggle("hidden", !opening);
      }
    };
    section.append(head, list);
    blocksWrap.append(section);
  }
  panel.append(blocksWrap);
  if (data.research) FundamentalResearch.render(panel, data);
}

async function addTicker() {
  const input = $("fund-ticker-input");
  const t = input.value.trim().toUpperCase();
  if (!t) return;
  input.value = "";
  $("fund-status").textContent = `Agregando ${t}…`;
  try {
    const res = await fetch(`/api/watchlist/${encodeURIComponent(t)}`, { method: "POST", headers: { "X-Auth-Token": state.token } });
    if (res.status === 401) throw new Error("Abre Cross Monitor para iniciar sesión y vuelve a esta página.");
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`);
    state.selected = t;
    SelectedTicker.set(t);
    await load();
  } catch(e) {
    $("fund-status").textContent = `No se pudo agregar ${t}: ${e.message}`;
  }
}
$("fund-add-btn").onclick = addTicker;
$("fund-ticker-input").addEventListener("keydown", e => { if (e.key === "Enter") addTicker(); });

$("update").onclick = () => load(true);

async function main() {
  state.token = await savedToken().catch(() => "");
  await load();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
}
MobileDetail.init($("fund-detail"), () => { if (state.selected) selectTicker(state.selected, false); }, () => load(true));
main();
