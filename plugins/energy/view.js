/* AC energy info screen. Room and currency stay as tapped until the page reloads. */
(function () {
  let selected = null; // room ID; null = whole house
  let crc = false;
  let last = null;

  function render(el, data, ctx) {
    last = [el, data, ctx];
    if (!data.rooms.length) {
      el.innerHTML = ctx.message("No usage recorded in the last 30 days.");
      return;
    }
    const sum = (key, field) => data.rooms.reduce((s, r) => s + r[key][field], 0);
    const house = {
      name: "All rooms",
      today: { kwh: sum("today", "kwh"), hours: sum("today", "hours") },
      month: { kwh: sum("month", "kwh"), hours: sum("month", "hours") },
      daily: data.dates.map((_, i) => data.rooms.reduce((s, r) => s + r.daily[i], 0)),
    };
    const room = data.rooms.find((r) => r.id === selected) || house;
    const cost = (kwh) => {
      const usd = kwh * data.usd_per_kwh;
      return crc ? `₡${Math.round(usd * data.crc_per_usd).toLocaleString("en-US")}` : `$${usd.toFixed(2)}`;
    };
    const num = (n) => n.toFixed(n < 10 ? 1 : 0);

    const row = (r, key) => {
      const on = r === room;
      return `<button data-room="${ctx.esc(key)}" aria-pressed="${on}" style="display:flex;align-items:center;gap:8px;min-height:0;padding:0 12px;text-align:left;font-size:14px;background:${on ? "var(--cool-bg)" : "var(--bg2)"};${on ? "border-color:var(--cool)" : ""}">
        <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${ctx.esc(r.name)}</span>
        <span style="color:var(--text2);font-size:13px">${cost(r.month.kwh)}</span></button>`;
    };
    const cell = (label, v) => `<div class="wx-cell" style="gap:2px;padding:6px 2px;flex:1">
        <span class="wx-sub">${label}</span>
        <span style="font-size:22px;font-weight:600">${cost(v.kwh)}</span>
        <span class="wx-sub">${num(v.kwh)} kWh · ${num(v.hours)} h on</span></div>`;

    const W = 470, H = 158, top = 20, bottom = 136;
    const n = data.dates.length, slot = W / n;
    const max = Math.max(...room.daily);
    const peak = room.daily.indexOf(max);
    const fmt = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC", month: "short", day: "numeric" });
    const bars = room.daily
      .map((kwh, i) => {
        const h = max ? (kwh / max) * (bottom - top) : 0;
        return h
          ? `<rect x="${(i * slot + 1).toFixed(1)}" y="${(bottom - h).toFixed(1)}" width="${(slot - 2).toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="var(--cool)" opacity="${i === n - 1 ? 1 : 0.65}"/>`
          : "";
      })
      .join("");
    const ticks = [0, 7, 14, 21, n - 1]
      .map((i) => `<text x="${i === n - 1 ? W : i * slot}" y="${H - 6}" text-anchor="${i === n - 1 ? "end" : "start"}" fill="var(--text2)" font-size="11">${i === n - 1 ? "Today" : ctx.esc(fmt(data.dates[i]))}</text>`)
      .join("");
    const peakX = Math.min(W - 34, Math.max(34, (peak + 0.5) * slot));

    const currency = (value, text, on) =>
      `<button data-crc="${value}" aria-pressed="${on}" style="height:36px;min-width:56px;padding:0 12px;font-size:14px${on ? ";background:var(--cool-bg);border-color:var(--cool)" : ""}">${text}</button>`;

    el.innerHTML = `
      <div style="display:flex;gap:16px;height:100%">
        <div style="width:270px;display:flex;flex-direction:column;gap:6px">
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--text2);padding:0 12px"><span>Tap a room</span><span>This month</span></div>
          <div style="flex:1;min-height:0;display:grid;gap:6px;grid-auto-rows:minmax(0,40px)">
            ${row(house, "")}${data.rooms.map((r) => row(r, r.id)).join("")}
          </div>
        </div>
        <div style="flex:1;min-width:0;display:flex;flex-direction:column;justify-content:space-between">
          <div style="display:flex;align-items:center;gap:8px">
            <span data-energy="name" style="flex:1;min-width:0;font-size:18px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${ctx.esc(room.name)}</span>
            ${currency("", "USD", !crc)}${currency("1", "CRC", crc)}
          </div>
          <div data-energy="totals" style="display:flex;gap:8px">${cell("Today", room.today)}${cell("This month", room.month)}</div>
          <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="Daily kWh, last 30 days" style="display:block">
            <line x1="0" x2="${W}" y1="${bottom}" y2="${bottom}" stroke="var(--border)"/>
            ${bars}
            ${max ? `<text x="${peakX.toFixed(1)}" y="${top - 6}" text-anchor="middle" fill="var(--text)" font-size="12">${num(max)} kWh</text>` : ""}
            ${ticks}
          </svg>
          <div style="font-size:11px;color:var(--text2);text-align:right">Estimates, at ${crc ? `₡${Math.round(data.usd_per_kwh * data.crc_per_usd)}` : `$${data.usd_per_kwh.toFixed(3)}`} per kWh</div>
        </div>
      </div>`;

    el.querySelectorAll("[data-room]").forEach((b) =>
      b.addEventListener("click", () => {
        selected = b.dataset.room || null;
        render(...last);
      }),
    );
    el.querySelectorAll("[data-crc]").forEach((b) =>
      b.addEventListener("click", () => {
        crc = !!b.dataset.crc;
        render(...last);
      }),
    );
  }

  // the whole house today, in the currency picked on the screen
  function brief(data) {
    const usd = data.rooms.reduce((s, r) => s + r.today.kwh, 0) * data.usd_per_kwh;
    const c = Math.round(usd * data.crc_per_usd);
    const colones = c >= 10000 ? `₡${Math.round(c / 1000)}k` : `₡${c}`;
    return { text: crc ? colones : `$${usd.toFixed(usd < 9.995 ? 2 : usd < 99.95 ? 1 : 0)}`, color: "var(--yellow)", label: "today" };
  }

  window.KioskPlugins.register("energy", { render, brief });
})();
