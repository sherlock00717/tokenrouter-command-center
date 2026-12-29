# Follow-ups: Local AI, standalone app, and memory — design

Date: 2026-12-25. Status: approved in chat (order accepted; memory target = no web engine).

## Intent and why

The Local AI page and the desktop window are first versions. This work makes them
complete: daily local-model tasks in one place, a desktop app that behaves like an
app (tray, close to tray, clear errors, notifications, install), and lower memory
by leaving the web engine. The browser dashboard stays fully available.

## Goals

- **Local AI page:** add a detected model as an account in one click; a live
  "Pulling tokens" badge on models that answer right now; a range choice
  (15 min / 1 h / 24 h) with a tokens/sec chart per model; Ollama host URL and
  login autostart editable in the page.
- **Standalone app:** tray icon with gateway state and quick actions; close to
  tray; an error page with a Start gateway button; desktop notifications for
  important events; lower memory with a native UI (no web engine); install and
  packaging.
- **Browser dashboard:** unchanged and always available.

## Non-goals

- Pulling or deleting Ollama models (needs model management; separate idea).
- Changes to gateway routing, limits, retries, or proxy logic.
- Remote or multi-user access. The app stays on loopback.
- The native app does not replace every dashboard screen in its first version.

## Anti-goals

- No Electron or bundled Chromium.
- No secrets in URLs, logs, or new places.
- No busy background loop; polling stays light and pauses when hidden.

## Constraints

- Server stays on `127.0.0.1:4000`; dashboard mutations use cookie + `X-TRCC-CSRF`.
- Stats come only from recorded request metadata (no prompts or completions).
- Desktop code uses system Python 3 and system libraries only:
  PyGObject, GTK 3 / 4, libadwaita, Ayatana AppIndicator 3, libnotify.
  All of these are installed on this machine.
- Each stage ends with typecheck/build, focused tests, service restart, and doc
  updates (`README.md`, `docs/CONTRACT.md`).

## Stage 1 — Local AI improvements (now)

### Decisions

- **One endpoint for the page.** Extend `GET /api/ollama/status` instead of adding
  separate endpoints. The page polls once per 5 s and gets state, models, stats,
  series, account link, and active count together.
  Alternative rejected: separate stats/series endpoints (more requests, more code).
- **Range values 15, 60, 1440 minutes**, default 60. Other values get HTTP 422.
  Buckets: 15 × 60 s, 12 × 300 s, 24 × 3600 s. Series value per bucket is
  weighted tokens/sec: sum of output tokens ÷ sum of request seconds.
- **Account link.** `/api/ollama/status` returns `account` for each model: the
  first account whose provider contains "ollama" and whose model equals the model
  name (`id`, `name`, `enabled`, `is_active`), else `null`.
- **Active count.** `active_requests` per model = sum of the gateway's in-flight
  requests per matching account. Shows the "Pulling tokens" badge.
- **Host URL.** New setting stored in the `settings` table under key `ollama_url`.
  Order: stored value → `TRCC_OLLAMA_URL` → `http://127.0.0.1:11434`.
  `PUT /api/ollama/settings {url}` validates scheme http/https, host, no
  credentials/path/query/fragment, max 200 chars. An empty `url` resets it.
  Existing accounts keep their own base URL; only discovery and new accounts use it.
- **Autostart.** `POST /api/ollama/autostart {enabled}` runs
  `systemctl --user enable|disable <unit>` for the Ollama unit
  (`TRCC_OLLAMA_SERVICE`, default `ollama.service`). Status includes
  `service.autostart_enabled` (from `systemctl --user is-enabled`).
- **UI placement.** URL field and autostart switch live on the Local AI page in
  the Ollama service card (same place as Start/Stop), not in Settings.
  My call: the controls for one service stay together.
- **Add as account.** Button on a model card without an account creates an
  account with name = model name, provider "Ollama (local)", base_url =
  `<detected url>/v1`, model = model name, enabled = true, no API key.
  The Accounts "Add local model" dialog also uses the detected URL.

### API shape (added or changed)

- `GET /api/ollama/status?range_minutes=15|60|1440` returns
  `{available, url, openai_base_url, error, service:{unit_name, active,
  autostart_enabled, available}, range_minutes, generated_at, models:[{name, size,
  modified_at, parameter_size, family, quantization_level, account, active_requests,
  stats:{requests, avg_tokens_per_sec, max_tokens_per_sec, min_tokens_per_sec,
  current_tokens_per_min, peak_tokens_per_min, total_tokens, series:[{ts,
  tokens_per_sec, requests}]}}]}`.
- `PUT /api/ollama/settings` `{url}` → `{ok, url}`; 400 on a bad URL.
- `POST /api/ollama/autostart` `{enabled}` → `{ok, service}`.

## Stage 2 — Tray, close to tray, error page

- Tray icon through a pure-DBus StatusNotifierItem (no new packages). Menu:
  Open, Start gateway, Stop gateway, Open in browser, a disabled line with gateway
  state, Quit. State refreshed every 5 s with a `GET /healthz` call.
  Alternative rejected: Gtk.StatusIcon (does not show on Wayland/Hyprland).
- Close to tray: closing the window hides it; the app keeps running until Quit.
  If no tray host is found, closing the window quits as today.
- Error page: when `/healthz` is unreachable or the page fails to load, show a
  local HTML page with a "Start gateway" button (runs `tokenrouter-ctl start`)
  and "Try again". Auto-retry every 5 s.

## Stage 3 — Notifications, then install and packaging

- Notifications: while the window is open or in the tray, check
  `/api/monitoring` every 15 s. One notification for each new event:
  a provider enters cooldown/error, an account enters hard stop, the gateway
  stops unexpectedly. Add a "Mute notifications" tray toggle. The event logic is a
  small pure Python module with unit tests.
- Install and packaging: `install.sh` installs the desktop entry for the native app
  (stage 4), keeps the CLI, and validates the entry. Decide in that stage between
  install-only and a PKGBUILD; `makepkg` is available.

**Stage 3 decisions (implemented):** Install-only per-user packaging, no PKGBUILD for now (a system package would need different paths and service model; review after stage 4). The desktop entry still launches `tokenrouter-ctl app` until the stage 4 native app exists. `install.sh` checks optional desktop window libraries, validates the desktop entry and its executable launcher target, and adds `~/.local/bin/tokenrouter-ctl` when safe; `uninstall.sh` removes that link only when it points to this app.

## Stage 4 — Memory: native UI, no web engine

- **Approach:** native GTK 4 + libadwaita app in `desktop/native/` using system
  Python. It talks to the same REST API with a session cookie obtained through the
  launcher ticket. No WebKit, no Chromium.
  Why GTK 4 + libadwaita: already installed, same PyGObject stack as the window
  code, no new runtime. Qt 6 / PySide6 is installed too, but it adds Qt libraries
  and a second UI stack.
- **Scope of the first native version:** sidebar with Overview (gateway state, live
  totals, active accounts), Monitoring (providers and accounts), Local AI (full),
  Accounts (list, enable/disable), History (recent requests), Settings (numeric
  settings and autostart). Proxies, Hermes, and account editing stay in the browser,
  with an "Open full dashboard in browser" menu item.
- **Fallback:** keep the WebKit window as `tokenrouter-ctl app --web` until the
  native app reaches parity. After measuring, decide to remove or keep it.
- **Measurement:** PSS of the native app processes when idle and during one minute
  of live data, compared with the 433 MB PSS of the WebKit window. Target: under
  150 MB PSS with all views usable. If the target is missed, report the numbers and
  decide together.
- Size: large; several sessions.

## Left to the builder

Per stage: implement, add focused tests, restart the service, verify the API live,
and update `README.md` and `docs/CONTRACT.md`.
