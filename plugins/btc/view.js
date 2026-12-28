/* Bitcoin info screen. Currency and range stay as tapped until the page reloads. */
(function () {
  let range = "24h";
  let useLocal = false;
  let last = null; // [el, data, ctx], so a tap can redraw at once

  function render(el, data, ctx) {
    last = [el, data, ctx];
    const { currency, rate } = data.local;
    const hasLocal = currency !== "USD";
    const local = useLocal && hasLocal && rate !== null;
    const money = (usd) =>
      (local ? usd * rate : usd).toLocaleString("en-US", {
        style: "currency",
        currency: local ? currency : "USD",
        currencyDisplay: "narrowSymbol",
        minimumFractionDigits: 0,
        maximumFractionDigits: 0,
      });

    const pts = data.ranges[range];
    const first = pts[0], end = pts[pts.length - 1];
    const change = data.price - first[1];
    const pct = (change / first[1]) * 100;
    const flat = Math.abs(pct) < 0.005;
    const color = flat ? "var(--text2)" : change > 0 ? "var(--ok)" : "var(--err)";
    const sign = flat ? "" : change > 0 ? "▲ +" : "▼ −";

    const W = 760, H = 196, top = 24, bottom = 152;
    const hi = pts.reduce((m, p) => (p[1] > m[1] ? p : m));
    const lo = pts.reduce((m, p) => (p[1] < m[1] ? p : m));
    const x = (t) => ((t - first[0]) / (end[0] - first[0])) * (W - 8);
    const y = (v) => bottom - ((v - lo[1]) / (hi[1] - lo[1] || 1)) * (bottom - top);
    const f = (n) => n.toFixed(1);
    const line = pts.map(([t, v], i) => `${i ? "L" : "M"}${f(x(t))},${f(y(v))}`).join("");
    const label = ([t, v], dy, name) => {
      const lx = Math.min(W - 70, Math.max(70, x(t)));
      return `<circle cx="${f(x(t))}" cy="${f(y(v))}" r="3.5" fill="${color}" stroke="var(--bg)" stroke-width="2"/>
        <text x="${f(lx)}" y="${f(y(v) + dy)}" text-anchor="middle" fill="var(--text)" font-size="13">${name} ${ctx.esc(money(v))}</text>`;
    };
    const tick = range === "24h" ? { hour: "numeric" } : { month: "short", day: "numeric" };
    const ticks = [0.1, 0.3, 0.5, 0.7, 0.9]
      .map((k) => {
        const t = first[0] + k * (end[0] - first[0]);
        return `<text x="${f(x(t))}" y="${H - 6}" text-anchor="middle" fill="var(--text2)" font-size="12">${ctx.esc(new Date(t * 1000).toLocaleString(undefined, tick))}</text>`;
      })
      .join("");

    const button = (attr, text, on, disabled) =>
      `<button ${attr} aria-pressed="${on}" ${disabled ? "disabled" : ""} style="height:40px;min-width:64px;padding:0 14px;font-size:15px${on ? ";background:var(--cool-bg);border-color:var(--cool)" : ""}${disabled ? ";opacity:.4" : ""}">${ctx.esc(text)}</button>`;

    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:14px;white-space:nowrap">
        <span data-btc="price" style="font-size:36px;font-weight:600;line-height:1">${ctx.esc(money(data.price))}</span>
        <span data-btc="change" style="font-size:17px;color:${color}">${sign}${ctx.esc(money(Math.abs(change)))} (${Math.abs(pct).toFixed(2)}%)</span>
        <span style="margin-left:auto;font-size:13px;color:var(--text2)">${local ? "at today's exchange rate" : "BTC-USD · Coinbase"}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Bitcoin price, ${range}" style="display:block;overflow:visible">
        <path d="${line}L${f(x(end[0]))},${bottom + 18}L0,${bottom + 18}Z" fill="${color}" opacity="0.12"/>
        <path d="${line}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>
        ${label(hi, -10, "High")}${label(lo, 18, "Low")}
        ${ticks}
      </svg>
      <div style="display:flex;gap:8px">
        ${Object.keys(data.ranges).map((r) => button(`data-range="${r}"`, r, r === range)).join("")}
        <span style="flex:1"></span>
        ${hasLocal ? button('data-local=""', "USD", !local) + button('data-local="1"', currency, local, rate === null) : ""}
      </div>`;

    el.querySelectorAll("[data-range]").forEach((b) =>
      b.addEventListener("click", () => {
        range = b.dataset.range;
        render(...last);
      }),
    );
    el.querySelectorAll("[data-local]").forEach((b) =>
      b.addEventListener("click", () => {
        useLocal = !!b.dataset.local;
        render(...last);
      }),
    );
  }

  // arrow = the last 24 hours, whichever range the screen is on
  function brief(data) {
    const p = data.price;
    const pct = (p / data.ranges["24h"][0][1] - 1) * 100;
    const trend = pct >= 0.05 ? "up" : pct <= -0.05 ? "down" : null;
    return {
      text: p >= 999500 ? `$${(p / 1e6).toFixed(2)}M` : `$${(p / 1000).toFixed(p >= 9950 ? 0 : 1)}k`,
      color: "#f7931a",
      trend,
      trendColor: trend === "up" ? "var(--ok)" : "var(--err)",
    };
  }

  window.KioskPlugins.register("btc", { render, brief });
})();
