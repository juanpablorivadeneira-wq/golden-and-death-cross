// Cross Monitor PWA — la UI consume la API del backend; no calcula indicadores.
"use strict";

// ═══════════════════════════════════════════════════════
//  TOKEN EN INDEXEDDB
// ═══════════════════════════════════════════════════════
const DB_NAME = "cross-monitor";
const STORE = "kv";

function idbOpen() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbGet(key) {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const req = db.transaction(STORE).objectStore(STORE).get(key);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbSet(key, value) {
  const db = await idbOpen();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(value, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

// ═══════════════════════════════════════════════════════
//  ESTADO
// ═══════════════════════════════════════════════════════
const state = {
  token: null,
  maType: "ema",
  fastLen: 50,
  slowLen: 200,
  tickers: [],        // [{ticker, price, regime, ...}] tal como llega de la API
  groups: [],
  selected: null,
  refreshing: false,
  order: "cruces",    // "cruces" | "riesgo" | "grupos": cómo se ordena la lista
  chartRange: 252,

  chart: null, priceSeries: null, fastSeries: null, slowSeries: null,
};
const GROUPS_PAGE_KEY = "cross";
const watchlistApi = (path, options) => api(`/watchlist${path}`, options);

// ═══════════════════════════════════════════════════════
//  API
// ═══════════════════════════════════════════════════════
async function api(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Auth-Token": state.token || "",
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    showAuth("Token inválido. Vuelve a ingresarlo.");
    throw new Error("No autorizado");
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch (e) { /* sin cuerpo */ }
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

// ═══════════════════════════════════════════════════════
//  AUTENTICACIÓN
// ═══════════════════════════════════════════════════════
function showAuth(message) {
  document.getElementById("auth-overlay").classList.remove("hidden");
  document.getElementById("auth-error").textContent = message || "";
}

async function tryLogin(token) {
  state.token = token;
  try {
    await api("/settings");            // cualquier endpoint autenticado sirve de prueba
    await idbSet("token", token);
    document.getElementById("auth-overlay").classList.add("hidden");
    await loadSettings();
    await refreshAll();

    return true;
  } catch (e) {
    state.token = null;
    return false;
  }
}

// ═══════════════════════════════════════════════════════
//  ALERTAS (registro local de la sesión)
// ═══════════════════════════════════════════════════════
function logAlert(text, type) {
  const log = document.getElementById("alert-log");
  const div = document.createElement("div");
  div.className = `entry ${type || ""}`;
  div.textContent = text;
  log.insertBefore(div, log.children[1] || null);
}

// ═══════════════════════════════════════════════════════
//  ACTUALIZACIÓN
// ═══════════════════════════════════════════════════════
// Al abrir la app se usan los precios guardados mientras sigan vigentes (fuera del horario
// de mercado no cambian). `force` es para el botón «Actualizar»: baja todo de nuevo.
async function refreshAll(opts) {
  const force = !!(opts && opts.force === true);
  if (state.refreshing) return;
  state.refreshing = true;
  document.getElementById("refresh-btn").disabled = true;
  const statusEl = document.getElementById("status-text");
  statusEl.textContent = "Consultando watchlist…";
  try {
    const scan = await api(force ? "/scan?refresh=true" : "/scan", { method: "POST" });
    if (scan.errors) logAlert(`${scan.errors} activo(s) no pudieron revisarse. Consulta el estado de cada tarjeta.`);
    const data = await api("/watchlist");
    state.groups = await WatchlistGroups.list(watchlistApi).catch(() => state.groups);
    const sameSettings = state.maType === data.ma_type && state.fastLen === data.fast_len && state.slowLen === data.slow_len;
    Object.keys(ohlcCache).forEach(k => delete ohlcCache[k]);
    state.maType = data.ma_type;
    state.fastLen = data.fast_len;
    state.slowLen = data.slow_len;
    updateMaLabels();

    // Detección de cambio de régimen respecto a lo que la UI ya mostraba
    for (const t of data.tickers) {
      const prev = state.tickers.find(x => x.ticker === t.ticker);
      if (sameSettings && prev && !prev.error && !t.error && prev.regime !== t.regime) {
        logAlert(`${t.ticker}: cambio en la posición de las medias. Revisa el historial para señales confirmadas.`, t.regime);
      }
    }
    state.tickers = data.tickers;
    await loadAlertHistory();

    const ok = data.tickers.filter(t => !t.error).length;
    const fail = data.tickers.length - ok;
    statusEl.textContent = fail === 0
      ? `${ok} tickers monitoreados · datos diarios (servidor)`
      : `${ok} OK · ${fail} con error de datos`;
    document.getElementById("last-update").textContent = new Date().toLocaleTimeString();
    renderWatchlist();

    if (!state.selected) {
      const saved = SelectedTicker.get();
      const preferred = saved && data.tickers.find(t => t.ticker === saved && !t.error);
      const first = preferred || data.tickers.find(t => !t.error);
      if (first) selectTicker(first.ticker);
    } else {
      renderChart(state.selected);
    }
  } catch (e) {
    statusEl.textContent = `Error: ${e.message}`;
  } finally {
    state.refreshing = false;
    document.getElementById("refresh-btn").disabled = false;
  }
}

// ═══════════════════════════════════════════════════════
//  WATCHLIST
// ═══════════════════════════════════════════════════════
function renderWatchlist() {
  updateSummary();
  const el = document.getElementById("watchlist");
  el.innerHTML = "";
  if (state.tickers.length === 0) {
    el.innerHTML = '<div class="empty">Agrega un ticker para comenzar el monitoreo.</div>';
    return;
  }
  if (state.order !== "grupos") {
    // Lista plana en tres secciones (ver cross-order.js): lo más cercano a cruzar arriba.
    for (const sec of CrossOrder.sections(state.tickers, state.order)) {
      const head = document.createElement("div"); head.className = `pc-section ${sec.tone}`; head.title = sec.hint;
      const title = document.createElement("span"); title.className = "t"; title.textContent = sec.title;
      const hint = document.createElement("span"); hint.className = "h"; hint.textContent = sec.hint;
      const count = document.createElement("span"); count.className = "n"; count.textContent = sec.items.length;
      head.append(title, hint, count);
      el.appendChild(head);
      if (!sec.items.length) {
        const empty = document.createElement("div"); empty.className = "pc-none"; empty.textContent = "Ninguno por ahora.";
        el.appendChild(empty);
      }
      for (const d of sec.items) el.appendChild(buildCard(d));
    }
    return;
  }
  // "Mis grupos": los grupos del usuario, y dentro de cada uno el mismo orden de próximos cruces.
  const rank = CrossOrder.rank(state.tickers);
  const ordered = [...state.tickers].sort((a, b) => rank.get(a.ticker) - rank.get(b.ticker));
  const sections = WatchlistGroups.bucket(ordered, state.groups);
  for (const section of sections) {
    // "Sin categoría" solo se muestra si tiene tickers; un grupo real se muestra
    // aunque esté vacío (recién creado) para poder renombrarlo o eliminarlo.
    if (!section.items.length && !section.name) continue;
    if (!section.name && state.groups.length === 0) {
      for (const d of section.items) el.appendChild(buildCard(d));
      continue;
    }
    const body = WatchlistGroups.renderSection(el, GROUPS_PAGE_KEY, section.name, section.items.length, {
      onMove: (dir) => moveGroupBy(section.name, dir),
      onRename: () => renameGroupPrompt(section.name),
      onDelete: () => deleteGroupPrompt(section.name),
    });
    if (!section.items.length) {
      const empty = document.createElement("div"); empty.className = "wg-empty";
      empty.textContent = "Sin tickers en este grupo todavía — asígnalos con «Editar lista».";
      body.appendChild(empty);
    }
    for (const d of section.items) body.appendChild(buildCard(d));
  }
}

// Fila de un ticker: arriba el régimen de hoy (punto), el símbolo, hace cuánto cruzó y el
// precio; abajo UNA frase con lo que viene y la barra con la probabilidad de ese cruce.
// Todo el texto se escribe con textContent (el mensaje de error viene del servidor).
function buildCard(d) {
  const t = d.ticker;
  const st = CrossOrder.status(d);
  const mk = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const card = mk("div", "card" + (state.selected === t ? " selected" : "") + (d.regime === "death" ? " state-death" : "") + (d.error ? " has-error" : ""));

  const top = mk("div", "pc-top");
  const dot = mk("i", `pc-dot ${d.error ? "" : d.regime}`);
  if (!d.error) dot.title = d.regime === "golden" ? "Hoy en Golden: media rápida sobre la lenta" : "Hoy en Death: media rápida bajo la lenta";
  top.append(dot, mk("span", "ticker", t));
  if (d.error) {
    const retry = mk("button", "retry", "Reintentar"); retry.type = "button";
    retry.addEventListener("click", (ev) => { ev.stopPropagation(); refreshAll({ force: true }); });
    top.append(retry);
  } else {
    const since = d.fresh_cross ? "cruzó en la última sesión" : d.sessions_since_cross != null ? `hace ${d.sessions_since_cross} ses` : "";
    const sess = mk("span", "sess-mini" + (d.fresh_cross ? " fresh" : ""), since);
    sess.title = d.cross_date ? `Último cruce: ${fechaCorta(d.cross_date)} (${haceCuanto(d.cross_date)})` : "Sin cruces en el historial disponible";
    top.append(sess, mk("span", "price", d.price.toFixed(2)));
  }
  top.append(WatchlistEdit.renderRemoveButton(() => removeTicker(t)));

  const bottom = mk("div", "pc-bottom");
  bottom.title = st.title;
  bottom.append(mk("span", `pc-status ${st.tone}`, st.text));
  if (!d.error) {
    const bar = mk("span", `pc-bar ${st.barTone}`), fill = mk("i");
    fill.style.width = `${st.fill != null ? Math.round(st.fill * 100) : 0}%`;
    bar.append(fill);
    bottom.append(bar);
    const chg = dayChange(d.change_pct);
    if (chg) bottom.append(chg);
  }
  card.append(top, bottom);

  // El selector de grupo solo aparece con "Editar lista" (ver .editing en styles.css).
  const picker = WatchlistGroups.renderPicker(state.groups, d.group, (value) => assignTickerGroup(t, value));
  picker.classList.add("wg-picker-card");
  card.append(picker);

  if (!d.error) {
    const select = () => { MobileDetail.open(); selectTicker(t); };   // en el teléfono abre el gráfico
    card.addEventListener("click", select);
    WatchlistEdit.makeFocusable(card, select);
  }
  return card;
}
async function assignTickerGroup(ticker, value) {
  if (value === "__new__") {
    const name = await WatchlistGroups.promptText("Nombre del nuevo grupo:");
    if (!name) { renderWatchlist(); return; }
    try { state.groups = await WatchlistGroups.create(watchlistApi, name); value = name; }
    catch(e) { logAlert(`No se pudo crear el grupo: ${e.message}`); renderWatchlist(); return; }
  }
  try {
    await WatchlistGroups.setTickerGroup(watchlistApi, ticker, value || null);
    const item = state.tickers.find(x => x.ticker === ticker);
    if (item) item.group = value || null;
    renderWatchlist();
  } catch(e) { logAlert(`No se pudo asignar el grupo: ${e.message}`); }
}
async function renameGroupPrompt(name) {
  const next = await WatchlistGroups.promptText("Nuevo nombre del grupo:", name);
  if (!next || next === name) return;
  try {
    state.groups = await WatchlistGroups.rename(watchlistApi, name, next);
    for (const x of state.tickers) if (x.group === name) x.group = next;
    renderWatchlist();
  } catch(e) { logAlert(`No se pudo renombrar el grupo: ${e.message}`); }
}
async function deleteGroupPrompt(name) {
  if (!(await WatchlistGroups.confirmAction(`¿Eliminar el grupo "${name}"? Los tickers vuelven a "Sin categoría".`))) return;
  try {
    state.groups = await WatchlistGroups.remove(watchlistApi, name);
    for (const x of state.tickers) if (x.group === name) x.group = null;
    renderWatchlist();
  } catch(e) { logAlert(`No se pudo eliminar el grupo: ${e.message}`); }
}
async function moveGroupBy(name, direction) {
  try { state.groups = await WatchlistGroups.move(watchlistApi, name, direction); renderWatchlist(); }
  catch(e) { logAlert(`No se pudo reordenar el grupo: ${e.message}`); }
}
async function createGroupPrompt() {
  const name = await WatchlistGroups.promptText("Nombre del nuevo grupo:");
  if (!name) return;
  try { state.groups = await WatchlistGroups.create(watchlistApi, name); setOrder("grupos"); renderWatchlist(); }  // se pasa a "Mis grupos" para que el grupo nuevo se vea
  catch(e) { logAlert(`No se pudo crear el grupo: ${e.message}`); }
}
document.getElementById("add-group-btn").addEventListener("click", createGroupPrompt);

async function addTicker() {
  const input = document.getElementById("ticker-input");
  const t = input.value.trim().toUpperCase();
  if (!t) return;
  input.value = "";
  const statusEl = document.getElementById("status-text");
  statusEl.textContent = `Consultando ${t}…`;
  try {
    await api(`/watchlist/${encodeURIComponent(t)}`, { method: "POST" });
    logAlert(`${t} agregado a la watchlist`);
    await refreshAll();
    selectTicker(t);
  } catch (e) {
    statusEl.textContent = `Error al agregar ${t}: ${e.message}`;
  }
}

async function removeTicker(t) {
  try {
    await api(`/watchlist/${encodeURIComponent(t)}`, { method: "DELETE" });
    state.tickers = state.tickers.filter(x => x.ticker !== t);
    if (state.selected === t) state.selected = null;
    renderWatchlist();
    if (!state.selected) {
      clearSeries();
      document.getElementById("chart-title").textContent = "Selecciona un ticker";
      const next = state.tickers.find(x => !x.error);
      if (next) selectTicker(next.ticker);
    }
  } catch (e) {
    logAlert(`No se pudo eliminar ${t}: ${e.message}`);
  }
}

// ═══════════════════════════════════════════════════════
//  GRÁFICO — lightweight-charts con series de la API
// ═══════════════════════════════════════════════════════
function initChart() {
  const container = document.getElementById("own-chart");
  container.innerHTML = "";
  if (typeof LightweightCharts === "undefined") {
    container.innerHTML = '<div class="empty">No se pudo cargar la librería de gráficos.</div>';
    return;
  }
  state.chart = LightweightCharts.createChart(container, {
    layout: { background: { color: "transparent" }, textColor: "#7C8494", fontFamily: "Consolas, monospace" },
    grid: { vertLines: { color: "#1A1E27" }, horzLines: { color: "#1A1E27" } },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    rightPriceScale: { borderColor: "#262B36" },
    timeScale: { borderColor: "#262B36", timeVisible: false },
    autoSize: true,
  });
  // En el teléfono el gráfico nace oculto (ancho 0): al mostrarse hay que encuadrarlo de nuevo.
  let ancho = container.clientWidth;
  new ResizeObserver(() => {
    const antes = ancho; ancho = container.clientWidth;
    const data = ohlcCache[state.selected];
    if (!antes && ancho && data) requestAnimationFrame(() => applyChartRange(data.bars.length));
  }).observe(container);
}

function clearSeries() {
  for (const key of ["priceSeries", "fastSeries", "slowSeries"]) {
    if (state[key]) { try { state.chart.removeSeries(state[key]); } catch (e) { /* ya removida */ } state[key] = null; }
  }
}

const ohlcCache = {};  // ticker -> respuesta de /quotes/{t}/ohlc

async function renderChart(t) {
  if (!state.chart || !MobileDetail.visible()) return;   // en el teléfono, con la lista a la vista, no se pide
  let data = ohlcCache[t];
  if (!data) {
    try {
      data = await api(`/quotes/${encodeURIComponent(t)}/ohlc`);
      ohlcCache[t] = data;
      setTimeout(() => delete ohlcCache[t], 5 * 60 * 1000); // TTL alineado con el backend
    } catch (e) {
      clearSeries();
      document.getElementById("chart-caption").textContent = `No se pudo cargar ${t}: ${e.message}`;
      logAlert(`No se pudo cargar el gráfico de ${t}: ${e.message}`);
      return;
    }
  }
  if (state.selected !== t) return; // el usuario cambió de ticker mientras cargaba

  const maLabel = state.maType.toUpperCase();
  clearSeries();

  state.priceSeries = state.chart.addCandlestickSeries({
    upColor: "#26A69A", downColor: "#EF5350",
    borderUpColor: "#26A69A", borderDownColor: "#EF5350",
    wickUpColor: "#26A69A", wickDownColor: "#EF5350",
  });
  state.priceSeries.setData(data.bars.map(b => ({ time: b.t, open: b.o, high: b.h, low: b.l, close: b.c })));

  state.fastSeries = state.chart.addLineSeries({
    color: "#E8B93E", lineWidth: 2, priceLineVisible: false, title: `${maLabel} ${state.fastLen}`,
  });
  state.slowSeries = state.chart.addLineSeries({
    color: "#5B8DEF", lineWidth: 2, priceLineVisible: false, title: `${maLabel} ${state.slowLen}`,
  });
  state.fastSeries.setData(data.bars.map((b, i) => data.ma_fast[i] != null ? { time: b.t, value: data.ma_fast[i] } : null).filter(Boolean));
  state.slowSeries.setData(data.bars.map((b, i) => data.ma_slow[i] != null ? { time: b.t, value: data.ma_slow[i] } : null).filter(Boolean));

  state.priceSeries.setMarkers(data.crosses.map(c => ({
    time: c.t,
    position: c.type === "golden" ? "belowBar" : "aboveBar",
    color: c.type === "golden" ? "#E8B93E" : "#E5484D",
    shape: c.type === "golden" ? "arrowUp" : "arrowDown",
    text: c.type === "golden" ? "GOLDEN" : "DEATH",
  })));
  applyChartRange(data.bars.length);
  updateSelectedMetrics();
}

function selectTicker(t) {
  state.selected = t;
  SelectedTicker.set(t);
  renderWatchlist();
  document.getElementById("chart-title").innerHTML = `<strong>${t}</strong> · Diario`;
  renderChart(t);
}

function updateMaLabels() {
  const maLabel = state.maType.toUpperCase();
  document.getElementById("ma-subtitle").textContent = `${maLabel} ${state.fastLen} / ${state.slowLen} · Diario`;
  document.getElementById("legend-fast").textContent = `${maLabel} ${state.fastLen}`;
  document.getElementById("legend-slow").textContent = `${maLabel} ${state.slowLen}`;
  document.getElementById("ma-type").value = state.maType;
}

async function loadSettings() {
  const s = await api("/settings");
  state.maType = s.ma_type;
  state.fastLen = s.fast_len;
  state.slowLen = s.slow_len;
  updateMaLabels();
}

// ═══════════════════════════════════════════════════════
//  NOTIFICACIONES PUSH (Web Push con VAPID)
// ═══════════════════════════════════════════════════════
function urlBase64ToUint8Array(base64) {
  const padding = "=".repeat((4 - base64.length % 4) % 4);
  const b64 = (base64 + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(b64);
  return Uint8Array.from([...raw].map(ch => ch.charCodeAt(0)));
}

async function enablePush() {
  const btn = document.getElementById("notif-btn");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    logAlert("Este navegador no soporta notificaciones push. En iPhone: instala la app desde Safari (Compartir → Agregar a pantalla de inicio) y ábrela desde el ícono.");
    return;
  }
  try {
    const health = await api("/health");
    if (!health.scan_daily && health.scan_interval_min <= 0) {
      logAlert("Modo manual: las alertas automáticas están desactivadas en el servidor.");
      return;
    }
    const config = await api("/alerts");
    if (!config.push_configured) {
      logAlert("Falta configurar las claves de notificaciones en el servidor. Las alertas sí se guardan en el historial.");
      return;
    }
    const perm = await Notification.requestPermission();
    if (perm !== "granted") {
      logAlert("Permiso de notificaciones denegado.");
      return;
    }
    const reg = await navigator.serviceWorker.ready;
    const { publicKey } = await api("/push/vapid-public-key");
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(publicKey),
      });
    }
    const json = sub.toJSON();
    await api("/push/subscribe", {
      method: "POST",
      body: JSON.stringify({ endpoint: json.endpoint, keys: json.keys }),
    });
    btn.textContent = "Notificaciones activas";
    logAlert("Notificaciones push activadas. El servidor avisará ante cualquier cruce.");
  } catch (e) {
    logAlert(`No se pudo activar el push: ${e.message}`);
  }
}

// ═══════════════════════════════════════════════════════
//  EVENTOS DE UI
// ═══════════════════════════════════════════════════════
function updateSummary() {
  document.getElementById("count-all").textContent = state.tickers.length;
  document.getElementById("count-golden").textContent = state.tickers.filter(d => !d.error && d.regime === "golden").length;
  document.getElementById("count-death").textContent = state.tickers.filter(d => !d.error && d.regime === "death").length;
  document.getElementById("count-near").textContent = state.tickers.filter(CrossOrder.likely).length;
}

function crossMaturity(sessions) {
  if (sessions == null) return null;
  if (sessions <= 5) return "Recién cruzado";
  if (sessions <= 60) return "Tendencia en desarrollo";
  return "Tendencia madura";
}

function updateSelectedMetrics() {
  const d = state.tickers.find(t => t.ticker === state.selected);
  const el = document.getElementById("selected-metrics");
  el.replaceChildren();
  if (!d || d.error) return;
  const crossValue = d.cross_date
    ? `${fechaCorta(d.cross_date)} · hace ${d.sessions_since_cross} ${d.sessions_since_cross === 1 ? "sesión" : "sesiones"}`
    : (d.history_start ? `Sin cruce desde ${d.history_start}` : "Fuera del historial");
  const maturity = crossMaturity(d.sessions_since_cross);
  for (const [label, value, color] of [["Último precio", d.price.toFixed(2), ""],
      ["Brecha entre medias", `${d.gap_pct.toFixed(2)}%`, d.regime],
      ["Último cruce", crossValue, ""]]) {
    const item = document.createElement("div");
    const title = document.createElement("span"); title.textContent = label;
    const valueEl = document.createElement("strong"); valueEl.textContent = value; valueEl.className = color;
    item.append(title, valueEl);
    if (label === "Último cruce" && maturity) {
      const tag = document.createElement("small"); tag.className = "maturity-tag"; tag.textContent = maturity;
      item.append(tag);
    }
    el.append(item);
  }
  document.getElementById("chart-caption").textContent = `Última barra: ${fechaCorta(d.bar_date)} · La sesión en curso puede variar. Alertas confirmadas a partir de las 17:00 de Nueva York.`;
}

function applyChartRange(count) {
  if (!state.chart) return;
  if (!state.chartRange) state.chart.timeScale().fitContent();
  else state.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, count - state.chartRange), to: count + 3 });
}

async function loadAlertHistory() {
  const [data, health] = await Promise.all([api("/alerts"), api("/health")]);
  document.getElementById("schedule-note").textContent = health.scan_daily ? "Revisión diaria · 17:00 Nueva York" : (health.scan_interval_min ? `Revisión cada ${health.scan_interval_min} minutos` : "Revisión manual");
  const list = document.getElementById("alert-history"); list.replaceChildren();
  if (!data.items.length) {
    const empty = document.createElement("div"); empty.className = "empty";
    empty.textContent = "Todavía no hay cruces nuevos registrados. La primera revisión establece la referencia; las siguientes guardan nuevas señales de sesiones cerradas.";
    list.append(empty);
  }
  for (const a of data.items) {
    const row = document.createElement("div"); row.className = "history-row";
    const ticker = document.createElement("strong"); ticker.textContent = a.ticker;
    const label = document.createElement("b"); label.className = a.regime; label.textContent = `${a.regime === "golden" ? "↗ Golden" : "↘ Death"} cross`;
    const detail = document.createElement("span");
    const hace = haceCuanto(a.cross_date);
    const cuando = document.createElement("b"); cuando.className = "ago"; cuando.textContent = hace;
    detail.title = `Fecha del cruce: ${a.cross_date}`;
    detail.append(fechaCorta(a.cross_date), ...(hace ? [" · ", cuando] : []), ` · ${a.ma_type.toUpperCase()} ${a.fast_len}/${a.slow_len} · ${a.price.toFixed(2)}`);
    row.append(ticker, label, detail); list.append(row);
  }
  document.getElementById("push-status").textContent = data.push_configured
    ? `${data.subscriptions} dispositivo(s) registrado(s). Activa las notificaciones en este navegador para recibir nuevos cruces.`
    : "Historial activo. Para recibir avisos fuera de la página falta configurar Web Push en el servidor.";
}

const ORDERS = ["cruces", "riesgo", "grupos"];
function setOrder(order) {
  state.order = ORDERS.includes(order) ? order : "cruces";
  document.querySelectorAll("[data-order]").forEach(b => {
    const on = b.dataset.order === state.order;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", on);
  });
  try { localStorage.setItem("cross-monitor:cross-order", state.order); } catch { /* sin localStorage: solo no se recuerda */ }
}
document.querySelectorAll("[data-order]").forEach(button => button.addEventListener("click", () => {
  setOrder(button.dataset.order);
  renderWatchlist();
}));
try { setOrder(localStorage.getItem("cross-monitor:cross-order")); } catch { setOrder("cruces"); }
document.querySelectorAll("[data-range]").forEach(button => button.addEventListener("click", () => {
  state.chartRange = Number(button.dataset.range);
  document.querySelectorAll("[data-range]").forEach(b => b.classList.toggle("active", b === button));
  const data = ohlcCache[state.selected];
  if (data) applyChartRange(data.bars.length);
}));

document.getElementById("add-btn").addEventListener("click", addTicker);
WatchlistEdit.bindToggle(document.getElementById("watchlist"), document.getElementById("edit-btn"));
document.getElementById("ticker-input").addEventListener("keydown", e => { if (e.key === "Enter") addTicker(); });
document.getElementById("refresh-btn").addEventListener("click", () => refreshAll({ force: true }));
document.getElementById("ma-type").addEventListener("change", async e => {
  try {
    await api("/settings", { method: "PUT", body: JSON.stringify({ ma_type: e.target.value }) });
    Object.keys(ohlcCache).forEach(k => delete ohlcCache[k]);
    await refreshAll();
  } catch (err) {
    logAlert(`No se pudo cambiar el tipo de MA: ${err.message}`);
  }
});
document.getElementById("notif-btn").addEventListener("click", enablePush);
document.getElementById("auth-btn").addEventListener("click", async () => {
  const token = document.getElementById("auth-input").value.trim();
  if (!token) return;
  if (!(await tryLogin(token))) {
    document.getElementById("auth-error").textContent = "Token incorrecto.";
  }
});
document.getElementById("auth-input").addEventListener("keydown", e => {
  if (e.key === "Enter") document.getElementById("auth-btn").click();
});

window.addEventListener("error", e => logAlert(`Error: ${e.message}`));

// ═══════════════════════════════════════════════════════
//  INICIO
// ═══════════════════════════════════════════════════════
async function main() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").catch(e => logAlert(`Service worker: ${e.message}`));
  }
  initChart();
  try {
    const response = await fetch("/api/settings");
    if (response.ok) {
      await loadSettings();
      await refreshAll();
      return;
    }
  } catch (e) {
    logAlert("No se pudo conectar al servidor. Vuelve a cargar la página.");
  }
  const saved = await idbGet("token").catch(() => null);
  // En 127.0.0.1/localhost (servidor local o .exe portátil) el token no
  // protege de nadie -- es el mismo "dev-token" fijo del código fuente, no
  // un secreto. Se prueba solo para no mostrarle esa pantalla a quien usa
  // la app en su propia PC; en un despliegue remoto (dominio real detrás
  // de Cloudflare Tunnel) esto no aplica y el login sigue exigiéndose.
  const isLocalHost = location.hostname === "127.0.0.1" || location.hostname === "localhost";
  const candidate = saved || (isLocalHost ? "dev-token" : null);
  if (candidate && await tryLogin(candidate)) return;
  showAuth();
}

MobileDetail.init(document.querySelector(".chart-panel"),
  () => { if (state.selected) renderChart(state.selected); },
  () => refreshAll({ force: true }));
main();
