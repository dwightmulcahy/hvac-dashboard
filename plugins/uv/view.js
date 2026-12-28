/* UV index info screen. Times are shown in the location's own timezone. */
(function () {
  // WHO exposure categories; `from` is the lowest whole index in each
  const LEVELS = [
    { from: 0, name: "Low", color: "#22c55e" },
    { from: 3, name: "Moderate", color: "#eab308" },
    { from: 6, name: "High", color: "#f97316" },
    { from: 8, name: "Very high", color: "#ef4444" },
    { from: 11, name: "Extreme", color: "#a855f7" },
  ];
  // The index is shown rounded, so 2.5 already reads as 3
  const PROTECT = 2.5;
  const DAY = 86400;
  const levelOf = (uv) => LEVELS.filter((l) => Math.round(uv) >= l.from).pop();

  // [start, end] of the span where the curve is at or above `min`, or null
  function spanAbove(pts, min) {
    let start = null, end = null;
    pts.forEach(([t, v], i) => {
      const cross = ([t0, a], [t1, b]) => t0 + ((t1 - t0) * (min - a)) / (b - a);
      const prev = pts[i - 1];
      if (v >= min) {
        if (start === null) start = prev ? cross(prev, [t, v]) : t;
        end = t;
      } else if (prev && prev[1] >= min) end = cross(prev, [t, v]);
    });
    return start === null ? null : [start, end];
  }

  function render(el, data, ctx) {
    const now = ctx.now / 1000;
    const off = data.utc_offset_secs;
    const midnight = Math.floor((now + off) / DAY) * DAY - off;
    const today = data.series.filter(([t]) => t >= midnight && t <= midnight + DAY);
    if (today.length < 2) {
      el.innerHTML = ctx.message("The UV forecast has run out. Waiting for new data.");
      return;
    }
    const fmt = (t, opts) => new Date((t + off) * 1000).toLocaleString(undefined, { timeZone: "UTC", ...opts });
    const clock = (t) => ctx.esc(fmt(t, { hour: "numeric", minute: "2-digit" }));

    let uv = today[today.length - 1][1];
    for (let i = 1; i < today.length; i++) {
      const [t0, a] = today[i - 1], [t1, b] = today[i];
      if (now >= t0 && now <= t1) uv = a + ((b - a) * (now - t0)) / (t1 - t0);
    }
    const level = levelOf(uv);
    const peak = today.reduce((m, p) => (p[1] > m[1] ? p : m));
    const span = spanAbove(today, PROTECT);

    // Daylight only: one hour either side of any UV
    const lit = today.filter(([, v]) => v > 0);
    const from = lit.length ? lit[0][0] - 3600 : midnight + 6 * 3600;
    const to = lit.length ? lit[lit.length - 1][0] + 3600 : midnight + 18 * 3600;
    const pts = today.filter(([t]) => t >= from && t <= to);
    const W = 760, H = 186, left = 74, top = 22, bottom = 160;
    const max = Math.max(4, Math.ceil(peak[1] + 0.5));
    const x = (t) => left + ((t - from) / (to - from)) * (W - left);
    const y = (v) => bottom - (v / max) * (bottom - top);
    const f = (n) => n.toFixed(1);
    let line = `M${f(x(pts[0][0]))},${f(y(pts[0][1]))}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p = [pts[i - 1] || pts[i], pts[i], pts[i + 1], pts[i + 2] || pts[i + 1]].map(([t, v]) => [x(t), y(v)]);
      line +=
        `C${f(p[1][0] + (p[2][0] - p[0][0]) / 6)},${f(Math.min(bottom, p[1][1] + (p[2][1] - p[0][1]) / 6))}` +
        ` ${f(p[2][0] - (p[3][0] - p[1][0]) / 6)},${f(Math.min(bottom, p[2][1] - (p[3][1] - p[1][1]) / 6))}` +
        ` ${f(p[2][0])},${f(p[2][1])}`;
    }
    const area = `${line}L${f(x(pts[pts.length - 1][0]))},${bottom}L${f(x(pts[0][0]))},${bottom}Z`;

    // hard colour steps at the rounded category edges
    const stops = LEVELS.map((l, i) => {
      const at = (v) => f(Math.min(1, Math.max(0, v / max)) * 100);
      const next = LEVELS[i + 1];
      return `<stop offset="${at(l.from ? l.from - 0.5 : 0)}%" stop-color="${l.color}"/><stop offset="${next ? at(next.from - 0.5) : 100}%" stop-color="${l.color}"/>`;
    }).join("");
    const grid = LEVELS.slice(1)
      .filter((l) => l.from < max)
      .map((l) => {
        const gy = f(y(l.from - 0.5));
        return `<line x1="${left}" x2="${W}" y1="${gy}" y2="${gy}" stroke="var(--border)" stroke-width="1"/>
          <text x="${left - 8}" y="${gy - 3}" text-anchor="end" fill="var(--text2)" font-size="11">${l.name}</text>`;
      })
      .join("");
    let ticks = "";
    for (let t = midnight; t <= to; t += 3 * 3600)
      if (x(t) >= left + 12 && x(t) <= W - 20)
        ticks += `<text x="${f(x(t))}" y="${H - 6}" text-anchor="middle" fill="var(--text2)" font-size="12">${ctx.esc(fmt(t, { hour: "numeric" }))}</text>`;
    const nowMark =
      now >= from && now <= to
        ? `<line x1="${f(x(now))}" x2="${f(x(now))}" y1="8" y2="${bottom}" stroke="var(--text2)" stroke-width="1"/>
           <circle cx="${f(x(now))}" cy="${f(y(uv))}" r="6" fill="var(--text)" stroke="var(--bg)" stroke-width="2"/>`
        : "";

    let advice = "No sun protection needed today";
    if (span) {
      if (now < span[0]) advice = `Sun protection from ${clock(span[0])}`;
      else if (now <= span[1]) advice = `Sun protection until ${clock(span[1])}`;
      else advice = "Below 3 for the rest of today";
    }
    const cell = (label, value) =>
      `<div class="wx-cell" style="gap:2px;padding:6px 2px"><span class="wx-sub">${label}</span><span style="font-size:18px;font-weight:600">${value}</span></div>`;

    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:12px;white-space:nowrap">
        <span data-uv="now" style="font-size:36px;font-weight:600;line-height:1">${Math.round(uv)}</span>
        <span data-uv="level" style="font-size:18px"><i style="display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;background:${level.color}"></i>${level.name}</span>
        <span data-uv="advice" style="font-size:16px">${advice}</span>
        <span data-uv="location" style="margin-left:auto;font-size:15px;color:var(--text2);overflow:hidden;text-overflow:ellipsis">${data.override ? "Temporary: " : ""}${ctx.esc(data.location)}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="UV index today" style="display:block">
        <defs><linearGradient id="uv-levels" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="${bottom}" y2="${top}">${stops}</linearGradient></defs>
        ${grid}
        <path d="${area}" fill="url(#uv-levels)" opacity="0.22"/>
        <path d="${line}" fill="none" stroke="url(#uv-levels)" stroke-width="2.5"/>
        ${nowMark}
        ${ticks}
      </svg>
      <div style="display:grid;grid-template-columns:1fr 1.4fr;gap:8px">
        ${cell("Today's peak", `${Math.round(peak[1])} ${levelOf(peak[1]).name} · ${clock(peak[0])}`)}
        ${cell("UV 3 or higher", span ? `${clock(span[0])} – ${clock(span[1])}` : "Not today")}
      </div>`;
  }

  // the sun takes the WHO category's color; a moon once the UV is gone
  function brief(data, ctx) {
    const now = ctx.now / 1000;
    const i = data.series.findIndex(([t]) => t > now);
    if (i < 1) return null;
    const [t0, a] = data.series[i - 1], [t1, b] = data.series[i];
    const uv = a + ((b - a) * (now - t0)) / (t1 - t0);
    if (uv <= 0) return { text: "0", icon: "moon", color: "var(--violet)" };
    const level = levelOf(uv);
    return { text: String(Math.round(uv)), color: level.color, label: level.name };
  }

  window.KioskPlugins.register("uv", { render, brief });
})();
