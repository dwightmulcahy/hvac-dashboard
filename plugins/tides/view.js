/* Tides info screen. Times are shown in the tide location's own timezone. */
(function () {
  const HOUR = 3600;
  const BACK = 3 * HOUR;
  const SPAN = 24 * HOUR;

  function heightAt(series, t) {
    for (let i = 1; i < series.length; i++) {
      const [t0, a] = series[i - 1];
      const [t1, b] = series[i];
      if (t >= t0 && t <= t1) return a + ((b - a) * (t - t0)) / (t1 - t0);
    }
    return null;
  }

  function render(el, data, ctx) {
    const now = ctx.now / 1000;
    const height = (m) => {
      const v = Math.round((ctx.imperial ? m * 3.28084 : m) * 10) / 10;
      return `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)} ${ctx.imperial ? "ft" : "m"}`;
    };
    const fmt = (t, opts) =>
      new Date((t + data.utc_offset_secs) * 1000).toLocaleString(undefined, { timeZone: "UTC", ...opts });
    const clock = (t) => fmt(t, { hour: "numeric", minute: "2-digit" });
    const level = heightAt(data.series, now);
    if (level === null) {
      el.innerHTML = ctx.message("The tide forecast has run out. Waiting for new data.");
      return;
    }
    const next = data.extremes.filter((e) => e.t > now).slice(0, 4);
    const rising = next.length ? next[0].type === "high" : null;
    const until = (t) => {
      const m = Math.max(0, Math.round((t - now) / 60));
      return m < 60 ? `in ${m}m` : `in ${Math.floor(m / 60)}h ${m % 60}m`;
    };

    const W = 760, H = 158, top = 26, bottom = 134;
    const from = now - BACK, to = from + SPAN;
    const pts = data.series.filter(([t]) => t >= from - HOUR && t <= to + HOUR);
    const hs = pts.map((p) => p[1]);
    const min = Math.min(...hs), max = Math.max(...hs), range = max - min || 1;
    const x = (t) => ((t - from) / SPAN) * W;
    const y = (h) => bottom - ((h - min) / range) * (bottom - top);
    const f = (n) => n.toFixed(1);
    // Catmull-Rom → Bézier: smooth curve through the hourly samples
    let line = `M${f(x(pts[0][0]))},${f(y(pts[0][1]))}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p = [pts[i - 1] || pts[i], pts[i], pts[i + 1], pts[i + 2] || pts[i + 1]].map(([t, h]) => [x(t), y(h)]);
      line +=
        `C${f(p[1][0] + (p[2][0] - p[0][0]) / 6)},${f(p[1][1] + (p[2][1] - p[0][1]) / 6)}` +
        ` ${f(p[2][0] - (p[3][0] - p[1][0]) / 6)},${f(p[2][1] - (p[3][1] - p[1][1]) / 6)}` +
        ` ${f(p[2][0])},${f(p[2][1])}`;
    }
    const area = `${line}L${f(x(pts[pts.length - 1][0]))},${bottom + 6}L${f(x(pts[0][0]))},${bottom + 6}Z`;

    // hour labels on whole 6-hour marks of the location's clock
    const step = 6 * HOUR;
    let ticks = "";
    for (let t = Math.ceil((from + data.utc_offset_secs) / step) * step - data.utc_offset_secs; t < to; t += step) {
      if (x(t) < 24 || x(t) > W - 24) continue;
      ticks += `<text x="${f(x(t))}" y="${H - 2}" text-anchor="middle" fill="var(--text2)" font-size="12">${ctx.esc(fmt(t, { hour: "numeric" }))}</text>`;
    }
    const marks = data.extremes
      .filter((e) => x(e.t) > 20 && x(e.t) < W - 20 && Math.abs(x(e.t) - x(now)) > 14)
      .map(
        (e) =>
          `<circle cx="${f(x(e.t))}" cy="${f(y(e.h))}" r="4" fill="var(--cool)" stroke="var(--bg)" stroke-width="2"/>` +
          `<text x="${f(x(e.t))}" y="${f(y(e.h) + (e.type === "high" ? -10 : -12))}" text-anchor="middle" fill="var(--text)" font-size="13">${height(e.h)}</text>`,
      )
      .join("");

    const cells = next
      .map(
        (e) => `<div class="wx-cell" style="gap:2px;padding:6px 2px">
          <span class="wx-sub">${e.type === "high" ? "▲ High" : "▼ Low"} · ${ctx.esc(fmt(e.t, { weekday: "short" }))}</span>
          <span style="font-size:18px;font-weight:600">${ctx.esc(clock(e.t))}</span>
          <span class="wx-sub">${height(e.h)}</span></div>`,
      )
      .join("");

    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:14px;white-space:nowrap">
        <span data-tide="level" style="font-size:36px;font-weight:600;line-height:1">${height(level)}</span>
        <span data-tide="trend" style="font-size:16px">${rising === null ? "" : `${rising ? "Rising" : "Falling"} · ${rising ? "high" : "low"} ${until(next[0].t)}`}</span>
        <span style="margin-left:auto;font-size:15px;color:var(--text2);overflow:hidden;text-overflow:ellipsis">${ctx.esc(data.location)}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Tide level over 24 hours" style="display:block;overflow:hidden">
        <path d="${area}" fill="var(--cool)" opacity="0.14"/>
        <path d="${line}" fill="none" stroke="var(--cool)" stroke-width="2"/>
        <line x1="${f(x(now))}" x2="${f(x(now))}" y1="8" y2="${bottom + 6}" stroke="var(--text2)" stroke-width="1"/>
        ${marks}
        <circle cx="${f(x(now))}" cy="${f(y(level))}" r="6" fill="var(--text)" stroke="var(--bg)" stroke-width="2"/>
        ${ticks}
      </svg>
      <div data-tide="next" style="display:grid;grid-template-columns:repeat(${next.length || 1},1fr);gap:8px">${cells}</div>
      <div style="font-size:11px;color:var(--text2);text-align:center">Relative to mean sea level · model estimate, not for navigation</div>`;
  }

  // arrow = which way the water is going
  function brief(data, ctx) {
    const now = ctx.now / 1000;
    const level = heightAt(data.series, now);
    if (level === null) return null;
    const next = data.extremes.find((e) => e.t > now);
    const v = Math.round((ctx.imperial ? level * 3.28084 : level) * 10) / 10;
    return {
      text: `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}${ctx.imperial ? "ft" : "m"}`,
      color: "#22d3ee",
      trend: next && (next.type === "high" ? "up" : "down"),
      trendLabel: next && (next.type === "high" ? "rising" : "falling"),
    };
  }

  window.KioskPlugins.register("tides", { render, brief });
})();
