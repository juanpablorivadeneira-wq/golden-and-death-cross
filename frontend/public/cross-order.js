/* Orden y estado de cada fila de la lista de Cross Monitor.
   Funciones puras, sin DOM: se prueban con node (frontend/tests/cross-order.test.cjs).

   La "cercanía" es la probabilidad histórica de que el cruce pendiente ocurra en
   20 sesiones (`cross_prob`, calculada en el backend para medias 50/200, EMA o SMA). Predice
   el CRUCE, no el retorno posterior: por eso las secciones se llaman "por cruzar"
   y no "oportunidad". */
(function (root) {
  "use strict";
  const LIKELY = 0.20;    // desde aquí cuenta como "por cruzar": en el historial cruzó ~1 de cada 5
  const SHOW_BAR = 0.05;  // por debajo de esto cruzó menos del 1 %: la barra queda vacía
  const NEVER = 1e9;

  const pending = d => d.regime === "golden" ? "death" : "golden";
  const prob = d => typeof d.cross_prob === "number" ? d.cross_prob : null;

  // Con otra configuración de medias no hay probabilidad medida: se usa la
  // estimación lineal de sesiones como aproximación para ordenar.
  function likely(d) {
    if (d.error) return false;
    const p = prob(d);
    return p != null ? p >= LIKELY : d.est_sessions_to_cross != null && d.est_sessions_to_cross <= 20;
  }
  function score(d) {
    const p = prob(d);
    if (p != null) return p;
    return d.est_sessions_to_cross == null ? 0 : Math.max(0, 1 - d.est_sessions_to_cross / 40);
  }

  const byScore = (a, b) => score(b) - score(a) || Math.abs(a.gap_pct) - Math.abs(b.gap_pct);
  const byRecent = (a, b) => (a.sessions_since_cross ?? NEVER) - (b.sessions_since_cross ?? NEVER);

  // "cruces", de mejor a peor: por cruzar a Golden -> Golden firme (el más reciente arriba)
  //   -> Golden por cruzar a Death -> Death sin giro.
  // "riesgo": por cruzar a Death -> Death vigente (el más reciente arriba) -> Golden firme.
  function sections(tickers, mode) {
    const good = tickers.filter(d => !d.error), bad = tickers.filter(d => d.error);
    const pick = (regime, wantLikely) => good.filter(d => d.regime === regime && (wantLikely == null || likely(d) === wantLikely));
    const out = mode === "riesgo" ? [
      { key: "to_death", tone: "death", title: "▼ Por cruzar a Death", hint: "más probable arriba", items: pick("golden", true).sort(byScore) },
      { key: "death", tone: "none", title: "Death vigente", hint: "más reciente arriba", items: pick("death").sort(byRecent) },
      { key: "golden", tone: "none", title: "Golden firme", hint: "más cerca del cruce arriba", items: pick("golden", false).sort(byScore) },
    ] : [
      { key: "to_golden", tone: "golden", title: "▲ Por cruzar a Golden", hint: "más probable arriba", items: pick("death", true).sort(byScore) },
      { key: "golden", tone: "none", title: "Golden vigente", hint: "más reciente arriba", items: pick("golden", false).sort(byRecent) },
      { key: "to_death", tone: "death", title: "▼ Golden por cruzar a Death", hint: "más probable arriba", items: pick("golden", true).sort(byScore) },
      { key: "death", tone: "none", title: "Death sin giro", hint: "menos lejos arriba", items: pick("death", false).sort(byScore) },
    ];
    if (bad.length) out.push({ key: "error", tone: "none", title: "Sin datos", hint: "", items: bad });
    return out;
  }

  // Posición de cada ticker en el orden "cruces": sirve para ordenar dentro de los grupos del usuario.
  function rank(tickers) {
    const map = new Map();
    sections(tickers, "cruces").forEach(sec => sec.items.forEach(d => map.set(d.ticker, map.size)));
    return map;
  }

  // Lo que dice la segunda línea de la fila y cuánto se llena la barra.
  function status(d) {
    if (d.error) return { text: d.error, tone: "none", barTone: "none", fill: null, title: "" };
    const to = pending(d), name = to === "golden" ? "Golden" : "Death", arrow = to === "golden" ? "▲" : "▼";
    const p = prob(d), est = d.est_sessions_to_cross;
    const gap = `${d.gap_pct >= 0 ? "+" : ""}${d.gap_pct.toFixed(2)}%`;
    const isLikely = likely(d);
    let text;
    if (isLikely && p != null) text = `${arrow} ${name}: ${Math.min(99, Math.round(p * 100))}% en 20 ses`;
    else if (isLikely) text = `${arrow} ${name} en ~${Math.max(1, Math.round(est))}–${Math.max(2, Math.round(est * 2))} ses`;
    else text = `${d.regime === "golden" ? "firme" : "sin giro"} · brecha ${gap}`;
    const parts = [];
    if (p != null) {
      parts.push(`Probabilidad histórica de que el cruce a ${name} ocurra en 20 sesiones: ${p < 0.01 ? "menos de 1" : Math.min(99, Math.round(p * 100))}%.`);
      if (typeof d.cross_price === "number") parts.push(`Para cruzar en ese plazo el precio necesita sostenerse ${to === "golden" ? "sobre" : "bajo"} ${d.cross_price.toFixed(2)}.`);
    }
    parts.push(`Brecha entre medias: ${gap}.`);
    if (est != null) parts.push(`Al ritmo actual: entre ${Math.max(1, Math.round(est))} y ${Math.max(2, Math.round(est * 2))} sesiones (la estimación suele quedarse corta).`);
    return { text, tone: isLikely ? to : "none", barTone: to, fill: p != null && p >= SHOW_BAR ? p : null, title: parts.join(" ") };
  }

  const api = { sections, rank, status, likely, score, LIKELY, SHOW_BAR };
  if (typeof module !== "undefined") module.exports = api;
  root.CrossOrder = api;
})(typeof window !== "undefined" ? window : globalThis);
