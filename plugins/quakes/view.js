/* Earthquakes info screen: newest first, strongest called out in the header. */
(function () {
  const ROWS = 5;
  const color = (m) => (m >= 6 ? "#ef4444" : m >= 5 ? "#f97316" : m >= 4 ? "#eab308" : "#22c55e");

  function render(el, data, ctx) {
    const now = ctx.now / 1000;
    const km = (n) => (ctx.imperial ? `${Math.round(n * 0.621371).toLocaleString("en-US")} mi` : `${n.toLocaleString("en-US")} km`);
    const ago = (t) => {
      const m = Math.max(0, Math.floor((now - t) / 60));
      if (m < 60) return `${m}m ago`;
      return m < 1440 ? `${Math.floor(m / 60)}h ago` : `${Math.floor(m / 1440)}d ago`;
    };
    // the list is up to one refresh old, so drop what has aged out since
    const quakes = data.quakes.filter((q) => q.t >= now - data.days * 86400);
    const scope = `Magnitude ${data.min_magnitude}+ within ${km(data.radius_km)} of ${ctx.esc(data.location)}, last ${data.days === 1 ? "day" : `${data.days} days`}`;
    if (!quakes.length) {
      el.innerHTML = `<div style="margin:auto;text-align:center"><div style="font-size:22px;font-weight:600;margin-bottom:8px">${data.capped ? "No recent results shown" : "No earthquakes"}</div><div style="font-size:14px;color:var(--text2)">${scope}</div></div>`;
      return;
    }
    const top = quakes.reduce((m, q) => (q.mag > m.mag ? q : m));
    const row = (q) => `<div data-quake style="display:flex;align-items:center;gap:14px;min-height:0;padding:0 14px 0 8px;background:var(--bg2);border-radius:8px">
        <span style="width:46px;text-align:center;font-size:19px;font-weight:600;border-left:4px solid ${color(q.mag)};padding-left:6px">${q.mag.toFixed(1)}</span>
        <span style="flex:1;min-width:0;font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${ctx.esc(q.place)}</span>
        <span style="font-size:13px;color:var(--text2);white-space:nowrap">${km(q.km)} away${q.depth_km === null ? "" : ` · ${km(q.depth_km)} deep`}</span>
        <span style="width:64px;text-align:right;font-size:13px;white-space:nowrap">${ago(q.t)}</span></div>`;
    el.innerHTML = `
      <div style="display:flex;align-items:baseline;gap:12px;white-space:nowrap">
        <span data-quakes="count" style="font-size:26px;font-weight:600;line-height:1.1">${data.capped ? "Latest " : ""}${quakes.length} ${quakes.length === 1 ? "earthquake" : "earthquakes"}</span>
        <span data-quakes="top" style="font-size:15px;color:var(--text2)">strongest${data.capped ? " shown" : ""} ${top.mag.toFixed(1)}, ${ago(top.t)}</span>
      </div>
      <div style="flex:1;min-height:0;display:grid;gap:6px;grid-auto-rows:minmax(0,42px);margin-top:8px">${quakes.slice(0, ROWS).map(row).join("")}</div>
      <div style="display:flex;justify-content:space-between;gap:12px;font-size:12px;color:var(--text2);white-space:nowrap">
        <span style="overflow:hidden;text-overflow:ellipsis">${scope}</span><span>${data.capped ? "Query limit reached · " : ""}${quakes.length > ROWS ? `Newest ${ROWS} shown · ` : ""}USGS</span></div>`;
  }

  // the strongest one listed, in its magnitude's color; a flat trace when quiet
  function brief(data, ctx) {
    const mags = data.quakes.filter((q) => q.t >= ctx.now / 1000 - data.days * 86400).map((q) => q.mag);
    if (!mags.length) return { text: "None", icon: "seismic-flat", color: "var(--text2)" };
    const top = Math.max(...mags);
    return { text: `M${top.toFixed(1)}`, color: color(top), label: "strongest" };
  }

  window.KioskPlugins.register("quakes", { render, brief });
})();
