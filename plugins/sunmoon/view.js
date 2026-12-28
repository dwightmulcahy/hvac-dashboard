/* Sun and moon info screen. Times are in the kiosk's own timezone. */
(function () {
  const PHASES = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"];

  // The four principal phases get about a day either side; the rest is between
  function phaseName(e) {
    const q = Math.round(e / 90);
    if (Math.abs(e - q * 90) < 7) return PHASES[(q * 2) % 8];
    return PHASES[Math.floor(e / 90) * 2 + 1];
  }

  function moonDisc(elongation, south) {
    const R = 46;
    const waxing = elongation < 180;
    const right = waxing !== south; // which side is lit
    const k = Math.cos((elongation * Math.PI) / 180);
    const bulge = k > 0 === right ? 0 : 1; // the terminator's side: crescent or gibbous
    return `<svg viewBox="-50 -50 100 100" width="104" height="104" aria-hidden="true" style="flex-shrink:0">
      <circle r="${R}" fill="var(--bg2)" stroke="var(--border)"/>
      <path d="M0,${-R}A${R},${R} 0 0 ${right ? 1 : 0} 0,${R}A${(Math.abs(k) * R).toFixed(2)},${R} 0 0 ${bulge} 0,${-R}Z" fill="#e5e2d5"/>
    </svg>`;
  }

  function render(el, data, ctx) {
    const now = ctx.now / 1000;
    const day = new Date(ctx.now);
    const from = new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime() / 1000;
    const to = new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1).getTime() / 1000;
    const today = (list, rising) => {
      const hit = list.find(([t, r]) => r === rising && t >= from && t < to);
      return hit ? hit[0] : null;
    };
    const fmt = (t, opts) => ctx.esc(new Date(t * 1000).toLocaleString(undefined, opts));
    const clock = (t) => (t === null ? "–" : fmt(t, { hour: "numeric", minute: "2-digit" }));
    const span = (a, b) => (a === null || b === null ? "–" : `${clock(a)} – ${clock(b)}`);
    const dur = (s) => `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;

    const rise = today(data.sun, true), set = today(data.sun, false);
    let sunLine;
    if (rise === null && set === null) sunLine = data.sun_up ? "Up all day" : "Below the horizon all day";
    else {
      const next = data.sun.find(([t]) => t > now);
      sunLine = next ? `${next[1] ? "Sunrise" : "Sunset"} in ${dur(next[0] - now)}` : "";
    }

    // sun's path: a half circle from sunrise to sunset
    const W = 330, H = 116, cx = W / 2, base = 100, R = 86;
    let sun = "";
    if (rise !== null && set !== null && now >= rise && now <= set) {
      const a = Math.PI * (1 - (now - rise) / (set - rise));
      sun = `<circle cx="${(cx + R * Math.cos(a)).toFixed(1)}" cy="${(base - R * Math.sin(a)).toFixed(1)}" r="9" fill="var(--amber)" stroke="var(--bg)" stroke-width="3"/>`;
    }
    const arc = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true" style="display:block;margin:0 auto">
      <path d="M${cx - R},${base}A${R},${R} 0 0 1 ${cx + R},${base}" fill="none" stroke="var(--amber)" stroke-width="2" stroke-dasharray="4 5" opacity="0.7"/>
      <line x1="30" x2="${W - 30}" y1="${base}" y2="${base}" stroke="var(--border)"/>
      <text x="${cx}" y="${base - 34}" text-anchor="middle" fill="var(--text2)" font-size="12">Daylight</text>
      <text data-sm="daylight" x="${cx}" y="${base - 12}" text-anchor="middle" fill="var(--text)" font-size="19" font-weight="600">${rise !== null && set !== null && set > rise ? dur(set - rise) : "–"}</text>
      ${sun}</svg>`;

    const pair = (label, value) => `<div style="display:flex;justify-content:space-between;gap:10px;font-size:14px;white-space:nowrap"><span style="color:var(--text2)">${label}</span><span>${value}</span></div>`;
    const big = (label, value) => `<div class="wx-cell" style="gap:2px;padding:0;flex:1;background:none"><span class="wx-sub">${label}</span><span style="font-size:22px;font-weight:600">${value}</span></div>`;
    const date = (t) => fmt(t, { weekday: "short", month: "short", day: "numeric" });
    const panel = (key, inner) => `<div data-sm="${key}" style="flex:1;min-width:0;display:flex;flex-direction:column;justify-content:space-between;background:var(--bg2);border-radius:10px;padding:12px 16px">${inner}</div>`;

    // golden hour: morning runs up through both heights, evening back down
    const golden = [
      [today(data.golden_low, true), today(data.golden_high, true)],
      [today(data.golden_high, false), today(data.golden_low, false)],
    ];

    el.innerHTML = `
      <div style="flex:1;min-height:0;display:flex;gap:12px">
        ${panel(
          "sun",
          `<div style="display:flex;justify-content:space-between;font-size:14px"><b style="font-size:16px">Sun</b><span style="color:var(--text2)">${sunLine}</span></div>
          ${arc}
          <div style="display:flex">${big("Sunrise", clock(rise))}${big("Sunset", clock(set))}</div>
          <div>${pair("Golden hour, morning", span(...golden[0]))}${pair("Golden hour, evening", span(...golden[1]))}</div>`,
        )}
        ${panel(
          "moon",
          `<div style="display:flex;align-items:center;gap:16px">${moonDisc(data.elongation, data.south)}
            <div style="min-width:0"><b style="font-size:16px">Moon</b><div data-sm="phase" style="font-size:19px;font-weight:600;margin-top:6px">${phaseName(data.elongation)}</div>
            <div style="font-size:14px;color:var(--text2)">${Math.round(data.illuminated * 100)}% lit</div></div></div>
          <div style="display:flex">${big("Moonrise", clock(today(data.moon, true)))}${big("Moonset", clock(today(data.moon, false)))}</div>
          <div>${[["Next full moon", data.next_full], ["Next new moon", data.next_new]]
            .sort((a, b) => a[1] - b[1])
            .map(([label, t]) => pair(label, date(t)))
            .join("")}</div>`,
        )}
      </div>
      <div style="font-size:11px;color:var(--text2);text-align:center;margin-top:6px">${ctx.esc(data.location)} · calculated, for a flat horizon</div>`;
  }

  // the next sunrise or sunset
  function brief(data, ctx) {
    const next = data.sun.find(([t]) => t > ctx.now / 1000);
    if (!next) return null;
    const time = new Date(next[0] * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    return {
      text: time.replace(/[^\d:]/g, ""),
      icon: next[1] ? "sunrise" : "sunset",
      color: next[1] ? "var(--amber)" : "var(--orange)",
      label: next[1] ? "sunrise" : "sunset",
    };
  }

  window.KioskPlugins.register("sunmoon", { render, brief });
})();
