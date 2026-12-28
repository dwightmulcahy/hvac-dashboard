/* Exchange rates info screen. Currency and range stay as tapped until the page reloads. */
(function () {
  const RANGES = { "30d": 30, "90d": 90, "1y": 365 };
  let range = "30d";
  let selected = null;
  let last = null;

  function render(el, data, ctx) {
    last = [el, data, ctx];
    const cur = data.rates.find((r) => r.currency === selected) || data.rates[0];
    const time = (iso) => Date.parse(`${iso}T12:00:00Z`) / 1000;
    const money = (v) => `₡${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const all = cur.points.map(([d, v]) => [time(d), v]);
    const end = all[all.length - 1];
    let pts = all.filter(([t]) => t >= end[0] - RANGES[range] * 86400);
    if (pts.length < 2) pts = all.slice(-2);
    const first = pts[0];
    const change = end[1] - first[1];
    const pct = (change / first[1]) * 100;
    const flat = Math.abs(pct) < 0.005;
    const fmt = (t, opts) => ctx.esc(new Date(t * 1000).toLocaleDateString(undefined, { timeZone: "UTC", month: "short", day: "numeric", ...opts }));

    const W = 760, H = 176, top = 24, bottom = 136;
    const hi = pts.reduce((m, p) => (p[1] > m[1] ? p : m));
    const lo = pts.reduce((m, p) => (p[1] < m[1] ? p : m));
    const x = (t) => ((t - first[0]) / (end[0] - first[0])) * (W - 8);
    const y = (v) => (hi[1] === lo[1] ? (top + bottom) / 2 : bottom - ((v - lo[1]) / (hi[1] - lo[1])) * (bottom - top));
    const f = (n) => n.toFixed(1);
    const line = pts.map(([t, v], i) => `${i ? "L" : "M"}${f(x(t))},${f(y(v))}`).join("");
    const label = ([t, v], dy, name) =>
      `<circle cx="${f(x(t))}" cy="${f(y(v))}" r="3.5" fill="var(--cool)" stroke="var(--bg)" stroke-width="2"/>
       <text x="${f(Math.min(W - 56, Math.max(56, x(t))))}" y="${f(y(v) + dy)}" text-anchor="middle" fill="var(--text)" font-size="13">${name} ${money(v)}</text>`;
    const ticks = [0.1, 0.3, 0.5, 0.7, 0.9]
      .map((k) => {
        const t = first[0] + k * (end[0] - first[0]);
        return `<text x="${f(x(t))}" y="${H - 4}" text-anchor="middle" fill="var(--text2)" font-size="12">${fmt(t, range === "1y" ? { day: undefined, year: "numeric" } : {})}</text>`;
      })
      .join("");
    const button = (attr, text, on) =>
      `<button ${attr} aria-pressed="${on}" style="height:40px;min-width:60px;padding:0 14px;font-size:15px${on ? ";background:var(--cool-bg);border-color:var(--cool)" : ""}">${text}</button>`;

    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:14px;white-space:nowrap">
        <span style="font-size:18px;color:var(--text2)">1 ${ctx.esc(cur.currency)} =</span>
        <span data-fx="rate" style="font-size:36px;font-weight:600;line-height:1">${money(end[1])}</span>
        <span data-fx="change" style="font-size:16px;color:var(--text2)">${flat ? "no change" : `${change > 0 ? "▲ +" : "▼ −"}${money(Math.abs(change))} (${Math.abs(pct).toFixed(2)}%)`}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${ctx.esc(cur.currency)} to CRC, ${range}" style="display:block;overflow:visible">
        <path d="${line}L${f(x(end[0]))},${bottom + 18}L0,${bottom + 18}Z" fill="var(--cool)" opacity="0.12"/>
        <path d="${line}" fill="none" stroke="var(--cool)" stroke-width="2" stroke-linejoin="round"/>
        ${label(hi, -10, "High")}${hi === lo ? "" : label(lo, 18, "Low")}
        ${ticks}
      </svg>
      <div style="display:flex;gap:8px">
        ${Object.keys(RANGES).map((r) => button(`data-range="${r}"`, r, r === range)).join("")}
        <span style="flex:1"></span>
        ${data.rates.length > 1 ? data.rates.map((r) => button(`data-currency="${ctx.esc(r.currency)}"`, ctx.esc(r.currency), r === cur)).join("") : ""}
      </div>
      <div style="font-size:11px;color:var(--text2);text-align:center">Reference rate for ${fmt(end[0])}, not your bank's · Frankfurter</div>`;

    el.querySelectorAll("[data-range]").forEach((b) =>
      b.addEventListener("click", () => {
        range = b.dataset.range;
        render(...last);
      }),
    );
    el.querySelectorAll("[data-currency]").forEach((b) =>
      b.addEventListener("click", () => {
        selected = b.dataset.currency;
        render(...last);
      }),
    );
  }

  // the first currency in the list; arrow = since the previous published rate
  function brief(data) {
    const points = data.rates[0].points;
    const v = points[points.length - 1][1];
    const change = v - points[points.length - 2][1];
    return {
      text: `₡${v.toFixed(v < 100 ? 2 : 0)}`,
      color: "#2dd4bf",
      trend: change > 0 ? "up" : change < 0 ? "down" : null,
      label: data.rates[0].currency,
    };
  }

  window.KioskPlugins.register("fx", { render, brief });
})();
