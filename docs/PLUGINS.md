# Kiosk info screens (plugins)

Extra kiosk screens behind the **Info** button. Plugins are first-party code
that ships in the image: adding one means a PR, not an install. They are not
sandboxed.

Set them up in the dashboard under Settings → Info screens. A screen appears on
the kiosk once it is ticked and its required settings are filled in. Plugins
with no required settings start unticked. With
several enabled, Info opens a picker and you swipe between screens.

## Adding one

```
plugins/<id>/            # lowercase letters, digits, _
  __init__.py            # empty
  manifest.json
  plugin.py              # async def fetch(cfg, http) -> JSON-serializable data
  view.js                # KioskPlugins.register("<id>", { render(el, data, ctx) })
```

Nothing else needs editing. `plugins/tides/` is the example to copy.

**manifest.json**: `name`, `icon` (a key of `ICON_PATHS` in `kiosk.html`),
`description`, `refresh_secs`, and `settings`: a list of
`{key, type, label, required?, help?}`. The dashboard form is generated from it.

| type | saved value |
|---|---|
| `text` | string |
| `number` | float |
| `date` | `YYYY-MM-DD` |
| `secret` | string; the API only reports whether it is set |
| `location` | `{lat, lon, name}`; the form takes a town or typed coordinates |

Set `uses_weather_location: true` to get the dashboard's weather location as
`cfg["weather_location"]` (`{lat, lon, name}` or `None`) and a refetch when it
changes.

Set `uses_usage: true` to get the dashboard's usage history as `cfg["usage"]` and
its settings as `cfg["settings"]`. Both are live: read, never modify.

Three keys exist for the weather screen: `uses_weather: true` passes the
dashboard's forecast as `cfg["weather"]`, `always_on: true` keeps a plugin
fetching while unticked, and `stale_secs` sets when its data counts as old.

**fetch(cfg, http)**: `http` is an `httpx.AsyncClient`. Raise
`plugins.PluginError("…")` for a message to show on the kiosk; anything else
becomes a generic message. Send API keys in headers, not the URL, because httpx
logs request URLs. Never block (no `time.sleep`, no `requests`): plugins share
the event loop with the HVAC worker.

**next_refresh(now)** (optional, in `plugin.py`): seconds until the next fetch,
instead of `refresh_secs`. `now` is an aware UTC datetime. `plugins/stocks/` uses
it to pause while the market is closed.

**render(el, data, ctx)**: draws into `el` (760×296). Called on open and about
every 12 s. `ctx` = `{now, imperial, esc, message, temp, wind, icon,
weatherIcon}`. Escape outside text with `ctx.esc()`. Don't make network calls.

**brief(data, ctx)** (optional): what the kiosk footer shows, or `null` for
nothing yet. Returns `{text, icon?, color?, trend?, trendColor?, label?,
trendLabel?}`: `text` is about 5 characters, `icon` replaces the manifest's,
`trend` (`"up"` or `"down"`) adds an arrow, and the labels are for screen
readers. Let the icon carry the state, so `text` can stay short. Pass it to
`register` beside `render`, and set `"footer": true` in the manifest to make the
screen selectable there.

## Behavior

- Footer icons are picked on the kiosk: Info → Footer icons. Three fit when the
  kiosk shows °C and °F together, four otherwise, with fewer if available width
  is smaller. Up to four choices are saved regardless of display size so hidden
  selections are preserved. The editor shows the saved and visible counts. The
  choice is stored in `plugins.json` and applies to every kiosk.
- Each plugin runs in its own task (`plugin_host.py`), apart from the HVAC loop.
- A fetch is cut off after 20 s. Failures retry after 1 min, doubling to 1 h,
  and the last good data stays up with a warning.
- Settings are in `plugins.json` next to the state file (override:
  `PLUGINS_FILE`). They are **not** in `/backup`, because they can hold keys.
- `fallback_location_from: "tides"` in a manifest passes that plugin's location as
  `cfg["fallback_location"]`, and refetches when it changes (see `plugins/surf/`).
- Fetched data is in memory only and is refetched on restart.

Surf forecasts use [Open-Meteo Marine](https://open-meteo.com/en/docs/marine-weather-api)
and its automatically selected models (Météo-France/Copernicus Marine, ECMWF,
NOAA and DWD as applicable). Offshore estimates are not for navigation.
