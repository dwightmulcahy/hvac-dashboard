/* Surf and sea info screen. Times are shown in the location's own timezone. */
(function () {
  const HOUR = 3600;
  const SPAN = 72 * HOUR;
  const POINTS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];

  function render(el, data, ctx) {
    const now = ctx.now / 1000;
    const hours = data.hours.filter((h) => h.t > now - HOUR && h.t <= now + SPAN);
    if (hours.length < 2) {
      el.innerHTML = ctx.message("The wave forecast has run out. Waiting for new data.");
      return;
    }
    const cur = hours[0];
    const show = (v, fn) => (v === null || v === undefined ? "–" : fn(v));
    const len = (m) => (ctx.imperial ? `${(m * 3.28084).toFixed(1)} ft` : `${m.toFixed(1)} m`);
    const from = (deg) => show(deg, (d) => POINTS[Math.round(d / 22.5) % 16]);
    const secs = (s) => show(s, (v) => `${Math.round(v)} s`);
    const fmt = (t, opts) => ctx.esc(new Date((t + data.utc_offset_secs) * 1000).toLocaleString(undefined, { timeZone: "UTC", ...opts }));

    const W = 760, H = 166, top = 24, bottom = 142;
    const first = hours[0].t, end = hours[hours.length - 1].t;
    const max = Math.max(0.5, ...hours.map((h) => h.wave)) * 1.05;
    const x = (t) => ((t - first) / (end - first)) * W;
    const y = (v) => bottom - (v / max) * (bottom - top);
    const f = (n) => n.toFixed(1);
    const line = hours.map((h, i) => `${i ? "L" : "M"}${f(x(h.t))},${f(y(h.wave))}`).join("");
    const peak = hours.reduce((m, h) => (h.wave > m.wave ? h : m));
    const peakX = Math.min(W - 80, Math.max(80, x(peak.t)));

    // a line at each local midnight, day name at each noon
    let days = "";
    const day = 24 * HOUR;
    for (let m = Math.floor((first + data.utc_offset_secs) / day) * day - data.utc_offset_secs; m < end; m += day) {
      if (m > first) days += `<line x1="${f(x(m))}" x2="${f(x(m))}" y1="10" y2="${bottom}" stroke="var(--border)"/>`;
      const noon = m + 12 * HOUR;
      if (x(noon) > 30 && x(noon) < W - 30)
        days += `<text x="${f(x(noon))}" y="${H - 6}" text-anchor="middle" fill="var(--text2)" font-size="12">${fmt(noon, { weekday: "short", day: "numeric" })}</text>`;
    }
    const cell = (label, value, sub) => `<div class="wx-cell" style="gap:2px;padding:6px 2px">
        <span class="wx-sub">${label}</span><span style="font-size:18px;font-weight:600">${value}</span><span class="wx-sub">${sub}</span></div>`;

    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:14px;white-space:nowrap">
        <span data-surf="wave" style="font-size:36px;font-weight:600;line-height:1">${len(cur.wave)}</span>
        <span style="font-size:16px">waves · ${secs(cur.period)} period</span>
        <span style="margin-left:auto;font-size:15px;color:var(--text2);overflow:hidden;text-overflow:ellipsis">${ctx.esc(data.location)}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Wave height, next 3 days" style="display:block">
        ${days}
        <path d="${line}L${W},${bottom}L0,${bottom}Z" fill="var(--cool)" opacity="0.14"/>
        <path d="${line}" fill="none" stroke="var(--cool)" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="${f(x(peak.t))}" cy="${f(y(peak.wave))}" r="4" fill="var(--cool)" stroke="var(--bg)" stroke-width="2"/>
        <text x="${f(peakX)}" y="${f(y(peak.wave) - 9)}" text-anchor="middle" fill="var(--text)" font-size="13">Peak ${len(peak.wave)} · ${fmt(peak.t, { weekday: "short", hour: "numeric" })}</text>
      </svg>
      <div data-surf="cells" style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px">
        ${cell("Swell", show(cur.swell, len), `${secs(cur.swell_period)} from ${from(cur.swell_from)}`)}
        ${cell("Wind", show(cur.wind_kmh, (v) => (ctx.imperial ? `${Math.round(v * 0.621371)} mph` : `${Math.round(v)} km/h`)), `from ${from(cur.wind_from)}`)}
        ${cell("Water", show(cur.water_c, (c) => (ctx.imperial ? `${Math.round((c * 9) / 5 + 32)}°F` : `${c.toFixed(1)}°C`)), "sea surface")}
      </div>
      <div style="font-size:11px;color:var(--text2);text-align:center">Open-Meteo · offshore model estimate · next 3 days · not for navigation</div>`;
  }

  // arrow = building or easing over the next 6 hours, by a tenth or more
  function brief(data, ctx) {
    const i = data.hours.findIndex((x) => x.t > ctx.now / 1000 - HOUR);
    if (i < 0) return null;
    const wave = data.hours[i].wave;
    const later = data.hours[i + 6];
    const ratio = later && wave > 0 ? later.wave / wave : 1;
    const trend = ratio >= 1.1 ? "up" : ratio <= 0.9 ? "down" : null;
    return {
      text: ctx.imperial ? `${(wave * 3.28084).toFixed(1)}ft` : `${wave.toFixed(1)}m`,
      color: "#38bdf8",
      trend,
      trendLabel: trend === "up" ? "building" : "easing",
    };
  }

  window.KioskPlugins.register("surf", { render, brief });
})();
