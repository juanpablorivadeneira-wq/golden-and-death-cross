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
  right.append(price, picker, WatchlistEdit.renderRemoveButton(() => removeTicker(t.ticker)));
  item.append(name, right);
  const select = () => selectTicker(t.ticker, false);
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

// Analistas: un dato de referencia, sin nota. Casi siempre dicen "comprar".
function renderAnalysts(container, an, price) {
  const art = document.createElement("article"); art.className = "analysts";
  const title = document.createElement("span"); title.className = "checks-title"; title.textContent = "Analistas";
  const line = document.createElement("p"); line.className = "analysts-line";
  if (!an.count) line.textContent = "Sin cobertura de analistas.";
  else {
    const b = an.breakdown;
    const split = b ? ` (${b.strong_buy + b.buy} compran, ${b.hold} mantienen, ${b.sell + b.strong_sell} venden)` : "";
    const strong = document.createElement("strong"); strong.textContent = an.label;
    line.append(strong, ` · ${an.count} analista${an.count === 1 ? "" : "s"}${split}`);
  }
  art.append(title, line);
  if (an.target != null) {
    const pct = an.upside_pct * 100;
    const target = document.createElement("p"); target.className = "analysts-line";
    const range = an.target_low != null && an.target_high != null ? ` · rango ${an.target_low.toFixed(2)}–${an.target_high.toFixed(2)}` : "";
    target.textContent = `Precio objetivo medio ${an.target.toFixed(2)} (${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% sobre ${price != null ? price.toFixed(2) : "el precio"})${range}`;
    art.append(target);
  }
  const foot = document.createElement("small"); foot.className = "checks-foot";
  foot.textContent = "Referencia, no señal: los analistas casi siempre recomiendan comprar y el objetivo se actualiza con retraso.";
  art.append(foot);
  container.append(art);
}

async function selectTicker(ticker, force) {
  state.selected = ticker;
  SelectedTicker.set(ticker);
  renderList();
  const panel = $("fund-detail"); panel.replaceChildren();
  const loading = document.createElement("div"); loading.className = "empty"; loading.textContent = `Cargando ${ticker}…`; panel.append(loading);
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
  const sub = document.createElement("span"); sub.textContent = [data.sector, data.industry].filter(Boolean).join(" · ") || data.quote_type;
  head.append(h2, sub); panel.append(head);
  // De cuándo es lo que se ve: el resumen (precio, ratios, analistas) se renueva con el
  // mercado; los estados financieros, una vez al día.
  const cuando = (iso) => iso ? new Date(iso).toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : null;
  const partes = [["Precio, ratios y analistas", cuando(data.as_of && data.as_of.info)],
                  ["Estados financieros", cuando(data.as_of && data.as_of.estados)]].filter(p => p[1]);
  if (partes.length) {
    const asOf = document.createElement("p"); asOf.className = "fund-asof";
    asOf.textContent = "Consultado · " + partes.map(p => `${p[0]}: ${p[1]}`).join(" · ");
    panel.append(asOf);
  }

  if (data.is_fund) {
    const note = document.createElement("div"); note.className = "empty";
    note.textContent = `${data.ticker} es un ${data.quote_type === "ETF" ? "ETF" : "fondo"}, no una empresa — el análisis fundamental no aplica.`;
    panel.append(note); return;
  }

  const summary = document.createElement("section"); summary.className = "fund-summary";
  if (data.checks) renderChecks(summary, data.checks);
  if (data.analysts) renderAnalysts(summary, data.analysts, data.price);
  panel.append(summary);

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
        cmp.className = `fm-compare ${!ok ? "weak" : d >= 10 ? "high" : d <= -10 ? "low" : ""}`;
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
main();
