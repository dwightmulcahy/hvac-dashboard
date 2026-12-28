/* Stocks info screen: one row per symbol, two columns past four symbols. */
(function () {
  const SESSION = 6.5 * 3600;

  function spark(q, color) {
    const W = 100, H = 40;
    const vals = q.series.map((p) => p[1]);
    const all = q.previous === null ? vals : [...vals, q.previous];
    const min = Math.min(...all), range = Math.max(...all) - min || 1;
    const start = q.series[0][0] - 300;
    const x = (t) => ((t - start) / SESSION) * W;
    const y = (v) => H - 2 - ((v - min) / range) * (H - 4);
    const line = q.series.map(([t, v], i) => `${i ? "L" : "M"}${x(t).toFixed(2)},${y(v).toFixed(2)}`).join("");
    const base =
      q.previous === null
        ? ""
        : `<line x1="0" x2="${W}" y1="${y(q.previous).toFixed(2)}" y2="${y(q.previous).toFixed(2)}" stroke="var(--text3)" stroke-width="1" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`;
    return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true" style="flex:1;min-width:0;height:100%;max-height:56px">${base}<path d="${line}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
  }

  function row(q, ctx) {
    const box = (inner) =>
      `<div data-stock="${ctx.esc(q.symbol)}" style="display:flex;align-items:center;gap:14px;min-height:0;padding:6px 14px;background:var(--bg2);border-radius:8px"><b style="font-size:18px;min-width:58px">${ctx.esc(q.symbol)}</b>${inner}</div>`;
    if (q.error) return box(`<span style="color:var(--text2);font-size:14px">${ctx.esc(q.error)}</span>`);
    const change = q.previous === null ? null : q.price - q.previous;
    const pct = change === null ? 0 : (change / q.previous) * 100;
    const flat = Math.abs(pct) < 0.005;
    const color = flat ? "var(--text2)" : pct > 0 ? "var(--ok)" : "var(--err)";
    const num = (n) => n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const text =
      change === null
        ? ""
        : `${flat ? "" : pct > 0 ? "▲ +" : "▼ −"}${num(Math.abs(change))} (${Math.abs(pct).toFixed(2)}%)`;
    return box(
      `${spark(q, color)}<span style="text-align:right;white-space:nowrap;min-width:112px"><span style="display:block;font-size:19px;font-weight:600">${num(q.price)}</span><span data-change style="font-size:12px;color:${color}">${text}</span></span>`,
    );
  }

  function render(el, data, ctx) {
    const n = data.quotes.length;
    const cols = n > 4 ? 2 : 1;
    const latest = Math.max(0, ...data.quotes.filter((q) => q.series).map((q) => q.series[q.series.length - 1][0]));
    const when = latest
      ? new Date(latest * 1000).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })
      : "";
    el.innerHTML = `
      <div data-stocks="asof" style="font-size:12px;color:var(--text2);text-align:right;height:16px">${latest ? `Prices as of ${ctx.esc(when)} · change from previous close` : ""}</div>
      <div style="flex:1;min-height:0;display:grid;gap:8px;grid-template-columns:repeat(${cols},minmax(0,1fr));grid-template-rows:repeat(${Math.ceil(n / cols)},minmax(0,88px));align-content:center;margin-top:4px">
        ${data.quotes.map((q) => row(q, ctx)).join("")}
      </div>`;
  }

  // the first symbol's change today; the chart itself points up or down
  function brief(data) {
    const q = data.quotes[0];
    if (!q || q.error || q.previous === null) return null;
    const pct = Math.round((q.price / q.previous - 1) * 1000) / 10;
    return {
      text: `${Math.abs(pct).toFixed(1)}%`,
      icon: pct < 0 ? "chart-line-down" : pct > 0 ? "chart-line" : "chart-line-flat",
      color: pct < 0 ? "var(--err)" : pct > 0 ? "var(--ok)" : "var(--text2)",
      label: `${q.symbol} ${pct < 0 ? "down" : pct > 0 ? "up" : "unchanged"}`,
    };
  }

  window.KioskPlugins.register("stocks", { render, brief });
})();
