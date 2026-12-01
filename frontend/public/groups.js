"use strict";
// Agrupación de watchlist en secciones colapsables -- compartido por Cross
// Monitor, Radar MA 200 y Análisis Fundamental (misma watchlist, mismos
// grupos, ver /api/watchlist/groups). Cada página inyecta su propio
// `watchlistApi(path, options)` ya resuelto con auth/manejo de 401; este
// módulo no sabe nada de eso, solo arma las llamadas y las secciones.
const WatchlistGroups = {
  list(api) { return api("/groups").then(r => r.groups); },
  create(api, name) { return api("/groups", { method: "POST", body: JSON.stringify({ name }) }).then(r => r.groups); },
  rename(api, oldName, newName) { return api(`/groups/${encodeURIComponent(oldName)}`, { method: "PUT", body: JSON.stringify({ name: newName }) }).then(r => r.groups); },
  remove(api, name) { return api(`/groups/${encodeURIComponent(name)}`, { method: "DELETE" }).then(r => r.groups); },
  move(api, name, direction) { return api(`/groups/${encodeURIComponent(name)}/move`, { method: "POST", body: JSON.stringify({ direction }) }).then(r => r.groups); },
  setTickerGroup(api, ticker, group) { return api(`/${encodeURIComponent(ticker)}/group`, { method: "PUT", body: JSON.stringify({ group }) }); },

  // Reparte `items` (cada uno con `.ticker` y `.group`) en el orden de
  // `groupNames`; lo no asignado (o cuyo grupo ya no existe) va al final
  // bajo un bucket "Sin categoría" (name: null).
  bucket(items, groupNames) {
    const byName = new Map(groupNames.map(n => [n, []]));
    const ungrouped = [];
    for (const item of items) {
      if (item.group && byName.has(item.group)) byName.get(item.group).push(item);
      else ungrouped.push(item);
    }
    const sections = groupNames.map(n => ({ name: n, items: byName.get(n) }));
    sections.push({ name: null, items: ungrouped });
    return sections;
  },

  isCollapsed(pageKey, name) {
    try { return localStorage.getItem(`wg-collapsed:${pageKey}:${name || ""}`) === "1"; }
    catch { return false; }
  },
  setCollapsed(pageKey, name, collapsed) {
    try { localStorage.setItem(`wg-collapsed:${pageKey}:${name || ""}`, collapsed ? "1" : "0"); }
    catch { /* localStorage no disponible (privado/bloqueado) -- se pierde solo la preferencia de colapso */ }
  },

  // Encabezado colapsable de una sección. `name` es null para "Sin
  // categoría" (sin controles de mover/renombrar/eliminar). Devuelve el
  // contenedor `body` donde la página debe agregar sus propias filas.
  renderSection(container, pageKey, name, count, handlers) {
    const wrap = document.createElement("div");
    wrap.className = "wg-section";
    const header = document.createElement("div");
    header.className = "wg-header";
    let collapsed = WatchlistGroups.isCollapsed(pageKey, name);
    const chev = document.createElement("button");
    chev.type = "button"; chev.className = "wg-chev"; chev.textContent = "▾";
    if (collapsed) chev.classList.add("collapsed");
    const title = document.createElement("span");
    title.className = "wg-title"; title.textContent = name || "Sin categoría";
    const countEl = document.createElement("span");
    countEl.className = "wg-count"; countEl.textContent = count;
    header.append(chev, title, countEl);
    const body = document.createElement("div");
    body.className = "wg-body";
    body.hidden = collapsed;
    if (name) {
      const actions = document.createElement("span");
      actions.className = "wg-actions";
      const mk = (label, title) => { const b = document.createElement("button"); b.type = "button"; b.className = "wg-icon-btn"; b.title = title; b.textContent = label; return b; };
      const up = mk("↑", "Subir grupo"), down = mk("↓", "Bajar grupo"), ren = mk("✎", "Renombrar grupo"), del = mk("🗑", "Eliminar grupo");
      up.onclick = (e) => { e.stopPropagation(); handlers.onMove?.("up"); };
      down.onclick = (e) => { e.stopPropagation(); handlers.onMove?.("down"); };
      ren.onclick = (e) => { e.stopPropagation(); handlers.onRename?.(); };
      del.onclick = (e) => { e.stopPropagation(); handlers.onDelete?.(); };
      actions.append(up, down, ren, del);
      header.append(actions);
    }
    header.addEventListener("click", () => {
      collapsed = !body.hidden;
      body.hidden = collapsed;
      chev.classList.toggle("collapsed", collapsed);
      WatchlistGroups.setCollapsed(pageKey, name, collapsed);
    });
    wrap.append(header, body);
    container.append(wrap);
    return body;
  },

  // Selector para asignar/cambiar el grupo de un ticker. `onChange(newGroupOrNull)`.
  renderPicker(groupNames, currentGroup, onChange) {
    const select = document.createElement("select");
    select.className = "wg-picker"; select.title = "Grupo";
    const opt = (value, text) => { const o = document.createElement("option"); o.value = value; o.textContent = text; return o; };
    select.append(opt("", "Sin categoría"));
    for (const g of groupNames) select.append(opt(g, g));
    select.append(opt("__new__", "+ Nuevo grupo…"));
    select.value = currentGroup || "";
    select.addEventListener("click", (e) => e.stopPropagation());
    select.addEventListener("change", (e) => { e.stopPropagation(); onChange(select.value); });
    return select;
  },

  // Diálogo propio (no usa prompt()/confirm() nativos -- no funcionan en
  // algunos contextos embebidos, y un diálogo con el estilo de la app es
  // mejor experiencia que el prompt gris del navegador de todas formas).
  _dialog(message, { input = false, defaultValue = "", confirmLabel = "Aceptar", danger = false } = {}) {
    return new Promise((resolve) => {
      const overlay = document.createElement("div"); overlay.className = "wg-dialog-overlay";
      const box = document.createElement("div"); box.className = "wg-dialog-box";
      const msg = document.createElement("p"); msg.textContent = message; box.append(msg);
      let field = null;
      if (input) {
        field = document.createElement("input"); field.type = "text"; field.value = defaultValue;
        field.className = "wg-dialog-input";
        box.append(field);
      }
      const actions = document.createElement("div"); actions.className = "wg-dialog-actions";
      const cancel = document.createElement("button"); cancel.type = "button"; cancel.textContent = "Cancelar";
      const ok = document.createElement("button"); ok.type = "button";
      ok.className = danger ? "primary wg-dialog-danger" : "primary"; ok.textContent = confirmLabel;
      actions.append(cancel, ok); box.append(actions);
      overlay.append(box); document.body.append(overlay);
      if (field) { field.focus(); field.select(); }
      // El listener de Escape se saca en TODOS los caminos de cierre (botón,
      // click en el fondo, Escape) -- si solo se sacaba en el propio Escape,
      // cerrar con un click dejaba un listener de keydown pegado al
      // document para siempre, uno por cada diálogo abierto en la sesión.
      const onKeydown = (e) => { if (e.key === "Escape") close(input ? null : false); };
      const close = (value) => {
        document.removeEventListener("keydown", onKeydown);
        overlay.remove();
        resolve(value);
      };
      cancel.onclick = () => close(input ? null : false);
      ok.onclick = () => close(input ? field.value.trim() : true);
      overlay.addEventListener("click", (e) => { if (e.target === overlay) close(input ? null : false); });
      document.addEventListener("keydown", onKeydown);
      if (field) field.addEventListener("keydown", (e) => { if (e.key === "Enter") ok.onclick(); });
    });
  },
  promptText(message, defaultValue = "") { return WatchlistGroups._dialog(message, { input: true, defaultValue }); },
  confirmAction(message, confirmLabel = "Eliminar") { return WatchlistGroups._dialog(message, { confirmLabel, danger: true }); },
};

// Ticker actualmente enfocado, compartido entre las 3 páginas (Cross Monitor,
// Radar MA 200, Análisis Fundamental) para que cambiar de página no reinicie
// la selección al primer ticker de la lista.
const SELECTED_TICKER_KEY = "cross-monitor:selected-ticker";
const SelectedTicker = {
  get() { try { return localStorage.getItem(SELECTED_TICKER_KEY) || null; } catch { return null; } },
  set(ticker) { try { if (ticker) localStorage.setItem(SELECTED_TICKER_KEY, ticker); } catch { /* localStorage no disponible */ } },
  clear() { try { localStorage.removeItem(SELECTED_TICKER_KEY); } catch { /* localStorage no disponible */ } },
};

// Botón "Editar lista" que revela los "×" de eliminar ticker (ver `.remove`
// en styles.css, oculto salvo dentro de `.editing`) -- mismo patrón en las 3
// páginas, factorizado acá para no triplicarlo.
const WatchlistEdit = {
  bindToggle(listEl, btnEl) {
    let editing = false;
    btnEl.addEventListener("click", () => {
      editing = !editing;
      listEl.classList.toggle("editing", editing);
      btnEl.textContent = editing ? "Listo" : "Editar lista";
      btnEl.classList.toggle("primary", editing);
    });
  },
  // Botón "×" listo para insertar en una fila de ticker; `onRemove` no recibe
  // argumentos (la página ya sabe qué ticker es por closure).
  renderRemoveButton(onRemove) {
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "remove"; btn.title = "Quitar de la lista"; btn.textContent = "×";
    btn.addEventListener("click", (e) => { e.stopPropagation(); onRemove(); });
    return btn;
  },
  // Hace que un contenedor no-<button> (necesario para poder anidar el "×")
  // se comporte como uno: foco por Tab y activación con Enter/Espacio.
  makeFocusable(el, onActivate) {
    el.tabIndex = 0;
    el.setAttribute("role", "button");
    el.addEventListener("keydown", (e) => {
      // Solo si el foco está en la fila misma: Enter/Espacio sobre el selector de grupo
      // o el "×" de adentro deben actuar sobre ese control, no seleccionar el ticker.
      if (e.target !== el) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onActivate(); }
    });
  },
};

// Fechas a la vista: «2026-11-18» se muestra «18-Nov-26», y `haceCuanto` dice hace cuánto
// fue en días de calendario («hoy», «ayer», «hace 12 días», «hace 5 meses», «hace 3 años»).
// La fecha se lee como día local, sin pasar por UTC, para que no se corra un día.
const MESES_CORTOS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"];
function _diaLocal(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
}
function fechaCorta(iso) {
  const d = _diaLocal(iso);
  return d ? `${String(d.getDate()).padStart(2, "0")}-${MESES_CORTOS[d.getMonth()]}-${String(d.getFullYear()).slice(-2)}` : (iso || "—");
}
function haceCuanto(iso, hoy = new Date()) {
  const d = _diaLocal(iso);
  if (!d) return "";
  const dias = Math.round((new Date(hoy.getFullYear(), hoy.getMonth(), hoy.getDate()) - d) / 86400000);
  if (dias < 0) return "";
  if (dias === 0) return "hoy";
  if (dias === 1) return "ayer";
  if (dias < 60) return `hace ${dias} días`;
  const meses = (hoy.getFullYear() - d.getFullYear()) * 12 + hoy.getMonth() - d.getMonth() - (hoy.getDate() < d.getDate() ? 1 : 0);
  if (meses < 24) return `hace ${meses} ${meses === 1 ? "mes" : "meses"}`;
  return `hace ${Math.floor(meses / 12)} años`;
}

// Cambio del día («+1.25%» en verde o rojo) para las filas de la lista. Solo se muestra en
// el teléfono (`.day-chg` en styles.css); devuelve null si el servidor no lo tiene.
function dayChange(pct) {
  if (pct == null || !Number.isFinite(pct)) return null;
  const el = document.createElement("span");
  el.className = `day-chg ${pct > 0 ? "up" : pct < 0 ? "down" : ""}`;
  el.textContent = `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
  el.title = "Cambio del último cierre contra el anterior";
  return el;
}

// En el teléfono se ve la lista o el detalle, nunca los dos (como en TradingView): tocar un
// activo abre su gráfico o su ficha a pantalla completa, y «‹ Lista» o el botón atrás del
// teléfono vuelven a la lista. En pantallas anchas no hace nada. El estilo está en
// styles.css (`body.m-detail`) y solo actúa en las páginas que llaman a `init`.
const MOBILE_DETAIL_KEY = "cross-monitor:mobile-detail";
const MobileDetail = {
  phone: window.matchMedia("(max-width:760px)"),
  panel: null, onShow: null, listScroll: 0,
  isPhone() { return this.phone.matches; },
  isOpen() { return document.body.classList.contains("m-detail"); },
  // ¿Está a la vista el panel de detalle? Si no lo está, no hace falta pedir sus datos.
  visible() { return !this.panel || !this.isPhone() || this.isOpen(); },

  // `panel`: el gráfico o la ficha. `onShow`: dibujarlo cuando vuelve a quedar a la vista.
  // `onRefresh`: lo que hace «Actualizar» (el botón de la página queda oculto en el detalle).
  init(panel, onShow, onRefresh) {
    this.panel = panel; this.onShow = onShow;
    const boton = (clase, texto, accion) => {
      const b = document.createElement("button"); b.type = "button"; b.className = clase; b.textContent = texto;
      b.addEventListener("click", accion); return b;
    };
    const bar = document.createElement("div"); bar.className = "m-bar";
    bar.append(boton("m-back", "‹ Lista", () => this.close()), boton("m-refresh quiet", "↻ Actualizar", () => onRefresh()));
    document.querySelector("main").before(bar);
    window.addEventListener("popstate", () => this._set(!!(history.state && history.state.mobileDetail), true));
    this.phone.addEventListener("change", () => { if (this.isOpen()) this._measure(); if (this.visible()) this.onShow(); });
    // Al recargar, o al llegar desde otra pestaña con un activo abierto, se sigue en el detalle.
    let recordado = false;
    try { recordado = sessionStorage.getItem(MOBILE_DETAIL_KEY) === "1"; } catch { /* sin sessionStorage */ }
    if (this.isPhone() && ((history.state && history.state.mobileDetail) || recordado)) this._set(true, false);
  },
  // La llama la lista al tocar un activo, antes de dibujarlo.
  open() {
    if (!this.panel || !this.isPhone() || this.isOpen()) return;
    this.listScroll = window.scrollY;
    history.pushState({ mobileDetail: true }, "");
    this._set(true, false);
  },
  close() {
    if (!this.isOpen()) return;
    if (history.state && history.state.mobileDetail) history.back();   // el resto lo hace `popstate`
    else this._set(false, false);
  },
  _set(open, avisar) {
    if (open === this.isOpen()) return;
    document.body.classList.toggle("m-detail", open);
    try { if (open) sessionStorage.setItem(MOBILE_DETAIL_KEY, "1"); else sessionStorage.removeItem(MOBILE_DETAIL_KEY); } catch { /* sin sessionStorage */ }
    if (open) {
      window.scrollTo({ top: 0, behavior: "instant" });
      this._measure();
      if (avisar && this.isPhone()) this.onShow();
    } else {
      const y = this.listScroll;
      requestAnimationFrame(() => window.scrollTo({ top: y, behavior: "instant" }));
    }
  },
  // Alto ya ocupado encima del panel, para que el gráfico llene justo el resto de la pantalla
  // (el menú fijo de abajo lo descuenta styles.css con `--nav-h`).
  _measure() {
    document.documentElement.style.setProperty("--m-used", `${Math.round(this.panel.getBoundingClientRect().top + window.scrollY) + 10}px`);
  },
};
