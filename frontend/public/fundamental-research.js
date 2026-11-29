/* Métricas avanzadas e histórico anual de Análisis Fundamental.
   Solo muestra lo que se calcula de los estados financieros: las calculadoras de WACC,
   escenarios e informe se quitaron porque dependían de supuestos escritos a mano
   (docs/DECISIONES.md, D11). */
(function (root) {
  "use strict";
  if (typeof document === "undefined") return;
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
  const num = v => Number.isFinite(v) ? v.toLocaleString("es", {maximumFractionDigits: 2}) : "Sin dato";
  const pct = v => Number.isFinite(v) ? `${num(v * 100)}%` : "Sin dato";
  function disclosure(label, parent) { const d = el("details", null, "research-section"); d.append(el("summary", label)); parent.append(d); return d; }

  function render(panel, data) {
    const r = data.research;
    const wrap = el("section", null, "research-tools");
    wrap.append(el("h3", "Más datos de los estados financieros"));
    wrap.append(el("p", `${r.coverage.available} de ${r.coverage.total} métricas con dato · Consulta ${new Date(r.as_of).toLocaleString()}`, "research-caption"));

    const advanced = disclosure("Métricas avanzadas · fórmulas y fuentes", wrap);
    const grid = el("div", null, "research-metrics");
    for (const m of r.blocks.flatMap(b => b.metrics)) {
      const d = el("details", null, "research-metric");
      const summary = el("summary"); summary.append(el("span", m.label), el("strong", m.display)); d.append(summary);
      d.append(el("p", m.explanation));
      const a = el("a", "Consultar fuente"); a.href = m.source; a.target = "_blank"; a.rel = "noopener noreferrer"; d.append(a);
      grid.append(d);
    }
    advanced.append(grid);

    const hist = disclosure("Histórico anual · ejercicios disponibles", wrap);
    hist.append(el("p", "Yahoo entrega unos 4 ejercicios: no alcanza para una tendencia de cinco años. ROIC usa capital promedio; no equivale al ROE trimestral del panel."));
    if (!r.history.length) hist.append(el("p", "La fuente no entregó estados anuales."));
    else {
      const box = el("div", null, "research-table-scroll"); const table = el("table");
      const tr = el("tr"); ["Cierre", "Ingresos", "FCF", "Margen bruto", "Margen operativo", "ROIC", "FCF / beneficio"].forEach(t => tr.append(el("th", t))); table.append(tr);
      for (const p of [...r.history].reverse()) {
        const row = el("tr");
        [p.date, `${num(p.revenue)} ${r.currency || ""}`, `${num(p.fcf)} ${r.currency || ""}`, pct(p.grossMargin), pct(p.operatingMargin), pct(p.roic), pct(p.conversion)].forEach(t => row.append(el("td", t)));
        table.append(row);
      }
      box.append(table); hist.append(box);
    }
    panel.append(wrap);
  }
  root.FundamentalResearch = { render };
})(typeof window !== "undefined" ? window : globalThis);
