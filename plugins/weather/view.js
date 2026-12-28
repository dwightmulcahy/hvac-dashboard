/* Weather info screen, also opened by tapping the weather in the kiosk footer.
   Forecast times are local to the configured location ("YYYY-MM-DDTHH:MM", no
   offset): read the digits, don't let Date shift them through the kiosk's zone. */
(function () {
  const time = (t, opts) => {
    const h = parseInt(String(t).slice(11, 13), 10);
    const m = parseInt(String(t).slice(14, 16), 10) || 0;
    return isNaN(h) ? "—" : new Date(2000, 0, 1, h, m).toLocaleTimeString(undefined, opts);
  };
  const clock = (t) => time(t, { hour: "numeric", minute: "2-digit" });
  function dayName(date, i) {
    if (i === 0) return "Today";
    const [y, m, d] = String(date).split("-").map(Number);
    return y && m && d ? new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short" }) : "";
  }
  const rain = (p) => (p !== null && p !== undefined && p >= 10 ? `${Math.round(p)}%` : "");

  function render(el, w, ctx) {
    const cond = (code, day) => ctx.weatherIcon(code, day) || ["cloud", "var(--text2)", ""];
    const [icon, color, label] = cond(w.code, w.is_day);
    const daily = w.daily || [], hourly = w.hourly || [];
    const today = daily[0] || {};
    const stat = (name, text, value) => `<div style="display:flex;align-items:center;gap:8px">${ctx.icon(name, 15, "var(--text3)")}<span class="wx-sub">${text}</span><span style="font-size:14px;white-space:nowrap;margin-left:auto">${value}</span></div>`;
    const cell = "padding:5px 2px;gap:2px;background:var(--bg2)";
    const hours = hourly
      .map((h) => {
        const [i, c] = cond(h.code, h.is_day);
        return `<div class="wx-cell" style="${cell}"><span class="wx-sub">${ctx.esc(time(h.time, { hour: "numeric" }))}</span>${ctx.icon(i, 18, c)}<span style="font-size:13px">${ctx.temp(h.temp_c)}</span><span class="wx-pop">${rain(h.precip_prob)}</span></div>`;
      })
      .join("");
    const days = daily
      .map((d, n) => {
        const [i, c] = cond(d.code, true);
        return `<div class="wx-cell" style="${cell}"><span class="wx-sub" style="color:var(--text)">${ctx.esc(dayName(d.time, n))}</span>
          <span style="display:flex;align-items:center;gap:6px">${ctx.icon(i, 22, c)}<span class="wx-pop">${rain(d.precip_prob)}</span></span>
          <span style="font-size:13px;white-space:nowrap">${ctx.temp(d.max_c)}</span><span class="wx-sub" style="white-space:nowrap">${ctx.temp(d.min_c)}</span></div>`;
      })
      .join("");

    el.innerHTML = `
      <div style="display:flex;align-items:center;gap:14px">
        ${ctx.icon(icon, 54, color)}
        <span data-wx="temp" style="font-size:38px;font-weight:600;line-height:1;white-space:nowrap">${ctx.temp(w.temp_c)}</span>
        <div style="min-width:0;display:flex;flex-direction:column;gap:3px;white-space:nowrap">
          <span style="font-size:15px">${label}</span>
          ${today.max_c === undefined || today.max_c === null ? "" : `<span class="wx-sub">H ${ctx.temp(today.max_c)} · L ${ctx.temp(today.min_c)}</span>`}
          <span data-wx="location" class="wx-sub" style="overflow:hidden;text-overflow:ellipsis">${ctx.esc(w.location)}</span>
        </div>
        <div style="display:grid;grid-template-columns:auto auto;gap:4px 22px;margin-left:auto">
          ${stat("sun", "Feels like", ctx.temp(w.feels_c))}
          ${stat("droplet", "Humidity", w.humidity === null || w.humidity === undefined ? "—" : `${Math.round(w.humidity)}%`)}
          ${stat("wind", "Wind", ctx.wind(w.wind_kmh))}
          ${stat("sunrise", "Sun", today.sunrise ? `${ctx.esc(clock(today.sunrise))} – ${ctx.esc(clock(today.sunset))}` : "—")}
        </div>
      </div>
      ${hours ? `<div data-wx="hourly" class="wx-row" style="grid-template-columns:repeat(${hourly.length},1fr)">${hours}</div>` : ""}
      ${days ? `<div data-wx="daily" class="wx-row" style="grid-template-columns:repeat(${daily.length},1fr)">${days}</div>` : ""}`;
  }

  window.KioskPlugins.register("weather", { render });
})();
