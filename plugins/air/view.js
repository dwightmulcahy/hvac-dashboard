/* Air quality info screen. The scale stays as tapped until the page reloads. */
(function () {
  const HOUR = 3600;
  const SPAN = 48 * HOUR;
  // `to` is the top of each band
  const SCALES = {
    us: {
      label: "US AQI",
      bands: [
        { to: 50, name: "Good", color: "#22c55e" },
        { to: 100, name: "Moderate", color: "#eab308" },
        { to: 150, name: "Unhealthy for sensitive groups", short: "Sensitive", color: "#f97316" },
        { to: 200, name: "Unhealthy", color: "#ef4444" },
        { to: 300, name: "Very unhealthy", color: "#a855f7" },
        { to: Infinity, name: "Hazardous", color: "#9f1239" },
      ],
    },
    eu: {
      label: "European AQI",
      bands: [
        { to: 20, name: "Good", color: "#22c55e" },
        { to: 40, name: "Fair", color: "#84cc16" },
        { to: 60, name: "Moderate", color: "#eab308" },
        { to: 80, name: "Poor", color: "#f97316" },
        { to: 100, name: "Very poor", color: "#ef4444" },
        { to: Infinity, name: "Extremely poor", color: "#a855f7" },
      ],
    },
  };
  let scale = "us";
  let last = null;

  function render(el, data, ctx) {
    last = [el, data, ctx];
    const now = ctx.now / 1000;
    const hours = data.hours.filter((h) => h.t > now - HOUR && h.t <= now + SPAN);
    if (hours.length < 2) {
      el.innerHTML = ctx.message("The air quality forecast has run out. Waiting for new data.");
      return;
    }
    const { bands } = SCALES[scale];
    const bandOf = (v) => bands.find((b) => Math.round(v) <= b.to);
    const cur = hours[0];
    const value = cur[scale];
    const band = bandOf(value);
    const fmt = (t, opts) => ctx.esc(new Date((t + data.utc_offset_secs) * 1000).toLocaleString(undefined, { timeZone: "UTC", ...opts }));

    const W = 760, H = 158, left = 74, top = 14, bottom = 134;
    const first = hours[0].t, end = hours[hours.length - 1].t;
    const peak = hours.reduce((m, h) => (h[scale] > m[scale] ? h : m));
    // always show at least the first two bands, so "good" looks low
    const max = Math.max(bands[1].to, peak[scale] * 1.15);
    const x = (t) => left + ((t - first) / (end - first)) * (W - left);
    const y = (v) => bottom - (v / max) * (bottom - top);
    const f = (n) => n.toFixed(1);
    const line = hours.map((h, i) => `${i ? "L" : "M"}${f(x(h.t))},${f(y(h[scale]))}`).join("");
    let floor = 0, stops = "", grid = "";
    for (const b of bands) {
      const lo = Math.min(1, floor / max) * 100, hi = Math.min(1, b.to / max) * 100;
      stops += `<stop offset="${f(lo)}%" stop-color="${b.color}"/><stop offset="${f(hi)}%" stop-color="${b.color}"/>`;
      if (floor < max) {
        const gy = y(floor);
        if (floor) grid += `<line x1="${left}" x2="${W}" y1="${f(gy)}" y2="${f(gy)}" stroke="var(--border)"/>`;
        if (gy - y(Math.min(b.to, max)) > 14)
          grid += `<text x="${left - 8}" y="${f(gy - 4)}" text-anchor="end" fill="var(--text2)" font-size="11">${(b.short || b.name).replace("Very unhealthy", "V. unhealthy").replace("Extremely poor", "Extreme")}</text>`;
      }
      floor = b.to;
    }
    let ticks = "";
    const step = 12 * HOUR;
    for (let t = Math.ceil((first + data.utc_offset_secs) / step) * step - data.utc_offset_secs; t <= end; t += step)
      if (x(t) > left + 24 && x(t) < W - 30)
        ticks += `<text x="${f(x(t))}" y="${H - 6}" text-anchor="middle" fill="var(--text2)" font-size="12">${fmt(t, { weekday: "short", hour: "numeric" })}</text>`;

    const cell = (label, v) => `<div class="wx-cell" style="gap:2px;padding:6px 2px"><span class="wx-sub">${label}</span>
        <span style="font-size:18px;font-weight:600">${v === null ? "–" : v < 10 ? v.toFixed(1) : Math.round(v)}</span><span class="wx-sub">µg/m³</span></div>`;
    const button = (key) => {
      const on = key === scale;
      return `<button data-scale="${key}" aria-pressed="${on}" style="height:38px;padding:0 14px;font-size:14px${on ? ";background:var(--cool-bg);border-color:var(--cool)" : ""}">${SCALES[key].label}</button>`;
    };

    el.innerHTML = `
      <div style="display:flex;align-items:center;gap:12px;white-space:nowrap">
        <span data-air="value" style="font-size:36px;font-weight:600;line-height:1">${Math.round(value)}</span>
        <span data-air="band" style="font-size:17px"><i style="display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;background:${band.color}"></i>${band.name}</span>
        <span style="flex:1"></span>${button("us")}${button("eu")}
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${SCALES[scale].label}, next 48 hours" style="display:block">
        <defs><linearGradient id="air-bands" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="${bottom}" y2="${top}">${stops}</linearGradient></defs>
        ${grid}
        <path d="${line}L${W},${bottom}L${left},${bottom}Z" fill="url(#air-bands)" opacity="0.2"/>
        <path d="${line}" fill="none" stroke="url(#air-bands)" stroke-width="2.5" stroke-linejoin="round"/>
        ${ticks}
      </svg>
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px">${cell("PM2.5", cur.pm25)}${cell("PM10", cur.pm10)}${cell("Saharan dust", cur.dust)}</div>
      <div style="font-size:11px;color:var(--text2);text-align:center">${ctx.esc(data.location)} · next 48 hours, regional model · CAMS, Open-Meteo</div>`;

    el.querySelectorAll("[data-scale]").forEach((b) =>
      b.addEventListener("click", () => {
        scale = b.dataset.scale;
        render(...last);
      }),
    );
  }

  // on the scale picked on the screen, in its band's color
  function brief(data, ctx) {
    const h = data.hours.find((x) => x.t > ctx.now / 1000 - HOUR);
    if (!h) return null;
    const band = SCALES[scale].bands.find((b) => Math.round(h[scale]) <= b.to);
    return { text: String(Math.round(h[scale])), color: band.color, label: band.name };
  }

  window.KioskPlugins.register("air", { render, brief });
})();
