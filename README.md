# TokenRouter Command Center

A local-first control plane, OpenAI-compatible routing gateway, and observability dashboard for TokenRouter-style upstream accounts. Enabled active accounts share traffic in round-robin order. It runs entirely on your machine, listens on port `4000`, stores everything in a private local data directory, and never phones home. Other devices on the local network are blocked unless you turn on LAN access in Settings; LAN access turns off after every service restart.

Version **1.1.0** · App ID `io.github.sherlock00717.tokenroutercommandcenter` · Runs on Linux with a systemd user session. Open source under the MIT License (see `LICENSE`).

---

## Table of contents

1. [Features](#features)
2. [Architecture](#architecture)
3. [Requirements](#requirements)
4. [Installation](#installation)
5. [First run](#first-run)
6. [Routing policy and terms compliance](#routing-policy-and-terms-compliance)
7. [Security model](#security-model)
8. [Settings reference](#settings-reference)
9. [Gateway limits, retries, and cooldowns](#gateway-limits-retries-and-cooldowns)
10. [Metrics and monitoring definitions](#metrics-and-monitoring-definitions)
11. [Health checks](#health-checks)
12. [Hermes integration](#hermes-integration)
13. [Launcher, service control, and autostart](#launcher-service-control-and-autostart)
14. [API reference](#api-reference)
15. [Backup and recovery](#backup-and-recovery)
16. [Troubleshooting](#troubleshooting)
17. [Testing and verification](#testing-and-verification)
18. [Uninstall](#uninstall)
19. [Project structure](#project-structure)
20. [Limitations and open items](#limitations-and-open-items)

---

## Features

- **Local OpenAI-compatible gateway** at `http://127.0.0.1:4000/v1` that serves active model IDs. Point Hermes or any OpenAI-compatible client at it and keep the real upstream provider key on your machine.
- **Key rotation in Settings.** The **Login and gateway key** card changes the key that unlocks the console and authenticates gateway clients. The new key takes effect at once with no restart, is saved to the local key file with private permissions, and signs out other browsers. A clear notice after the change says that gateway clients must use the new key now; the old key stops working for both the console and the gateway.
- **Account vault for upstream credentials.** Keys are encrypted at rest with Fernet, are write-only from the API and UI (`••••••••••••`), and are never returned by any endpoint.
- **Optional per-account outbound proxy.** Each account can store its own real proxy URL (`http://`, `https://`, `socks5://`, or `socks5h://`). The proxy is off by default. When it is off or no URL is stored, the account connects directly. Proxy credentials are encrypted at rest and never returned.
- **Automatic proxy pool and Tor routing.** Add proxies on the **Proxy Pool** page. Each account chooses a connection route: direct, one manual proxy, auto pool, or Tor. In auto pool mode the gateway selects a proxy automatically and rotates to the next proxy when one fails. Failed proxies get a growing cooldown. The distributor prefers healthy proxies, then the most proven ones (highest success count), then the least recently used, so traffic spreads out. After a proxy cooldown ends, the backend automatically re-checks that proxy: a passing probe resets the row (failures cleared, cooldown cleared) so the proxy joins the rotation again; a failing probe restarts a new cooldown (check interval `TRCC_PROXY_RECHECK_INTERVAL_SECONDS`, default 30s). Pool URLs are encrypted at rest and never returned. **Test & clean** on the Proxy Pool page runs an isolated sandbox test: each proxy sends one plain GET to a neutral check URL (`http://example.com/` by default, `TRCC_PROXY_CHECK_URL` overrides it). It does not use any account, gateway request, or request history. Working proxies stay and get a success mark; failing proxies are deleted. The test runs as a background job with progress, and it changes nothing if the check URL is unreachable without a proxy. Tor mode sends traffic through the local Tor SOCKS endpoint (`socks5h://127.0.0.1:9050` by default, `TRCC_TOR_PROXY_URL` overrides it) using a small set of SOCKS-isolated circuits so requests spread across exits, and a failed Tor circuit is retried on a fresh circuit before the request fails.
- **Local Ollama models and automatic setup.** The **Local AI** page checks for Ollama and local models at launch. If Ollama is missing, it can download a user-local Ollama runtime without root. If no model exists, it pulls a small default model (`qwen2.5:0.5b`, override with `TRCC_DEFAULT_OLLAMA_MODEL`). When Ollama is running, found models are added automatically as active local accounts with no provider or API key, and clients can request the model name directly. In Accounts, **Add local model** also lets you choose a local model manually.
- **Local LLM gateway, API and page.** Local Ollama models now run on a separate OpenAI-compatible gateway at `/local/v1` (`GET /models`, `POST /chat/completions`, `GET/PUT /config`) with its own control API at `/api/local-llm` (`status`, `refresh`, `config`, `start`, `stop`, `autostart`, `settings`). It talks directly to Ollama (`http://127.0.0.1:11434`) and does not use gateway accounts or the request distributor. Every time the service launches, the backend refreshes and checks each installed model (`/api/tags` + `/api/show`), scans free device memory (available RAM + free VRAM minus a 1 GB reserve) to estimate the maximum context tokens each model can handle right now, and records the reasoning efforts it supports (`off`/`low`/`medium`/`high` for thinking models, `off` otherwise). Requests can change the model and effort per call with `model` and `reasoning_effort` (or `effort`); the same changes to the default model and effort are available through `PUT /local/v1/config` and `PUT /api/local-llm/config`. Requests above the scanned max tokens return `max_tokens_exceeded`, and unsupported efforts return `invalid_effort`. Local gateway requests are recorded in request history. The page shows the gateway and API URLs, default model and effort controls, the device scan, each checked model with max tokens, efforts, check time, a live **Pulling tokens** badge and speed stats over 15m / 1h / 24h (average, max and min output tokens/sec, tokens/min with peak, and a tokens/sec chart), plus Ollama running state, **Start Ollama** / **Stop Ollama**, the Ollama host URL and **Start Ollama at login**. **Refresh & check** re-checks all models on demand. Legacy `/api/ollama/*` endpoints and Ollama accounts stay for compatibility.
- **LAN access (off after restart).** On the **Settings** page, turn on **Allow local network access** to open the dashboard and use the gateway from other devices on the same network. The app detects the current local IPv4 address automatically, shows the dashboard URL and gateway URL with copy buttons, and updates when the network changes. Requests from other devices get 403 until the switch is on. The switch lives in memory only: it turns off after every service restart. It can only be changed on the computer that runs the app. A firewall must allow TCP port 4000.
- **Device page and fan control.** Shows live CPU usage and temperature, RAM usage, each GPU (GPU0, GPU1) with usage, VRAM and temperature, and a **Fan control** section. On this machine, GPU0 is the NVIDIA card (`nvidia-smi`) and GPU1 is the AMD integrated GPU (`amdgpu` sysfs sensors). Fans come from Linux `/sys/class/hwmon` (`pwmN`, `pwmN_enable`, `fanN_input`, temperature inputs; `TRCC_HWMON_ROOT` overrides the root for tests). `GET /api/fans` lists each fan with speed percent, RPM, temperature, mode and whether the app user can write it. `PUT /api/fans/{id}` with `{mode:"manual", percent:0-100}` writes `pwmN_enable=1` and the pwm value; `{mode:"auto"}` writes `pwmN_enable=2` to return the fan to the kernel driver curve. Read-only fans and speed-only sensors are shown as read-only; when the device exposes no fan sensors the page says so. The page refreshes every 2 seconds and never stores readings.
- **Fan control permissions (one-time root install).** The service runs as a normal user, so Linux keeps hwmon `pwmN` and `pwmN_enable` files root-owned and fan control starts read-only. To grant write access safely, run once as root:
  ```bash
  ~/Applications/tokenrouter-command-center/scripts/install-fan-permissions
  ```
  The script installs a root-owned helper (`/usr/local/lib/tokenrouter-command-center/trcc-fan-perms`) and a narrow udev rule (`/etc/udev/rules.d/99-tokenrouter-fans.rules`) for hwmon `add|change` events. On each hwmon device it sets the owner to the service user and mode `0644` on `pwmN` and `pwmN_enable` files only; it never touches temperature, tachometer or other sensor files. It also applies the change to existing devices at once, so no service restart is needed; refresh the Device page. Options: `--status` shows the rule/helper and pwm ownership (no root needed), `--dry-run` prints the changes, `--user NAME` selects another service user, and `--uninstall` removes the rule/helper and returns pwm controls to root. `tokenrouter-ctl fan-permissions --status` shows the same state and prints the root command when run as a normal user. The app API never runs elevation commands itself; the Device page shows this command when pwm controls are read-only. `uninstall.sh` does not remove a system-wide rule; use `--uninstall` first if you no longer want fan control.
- **Round-robin across active accounts.** Several accounts can be active at the same time. Each new request goes to the next enabled active account in turn, and accounts over a hard stop are skipped until the limit resets.
- **Admission controls and hard stops.** Gateway RPM/TPM ceilings, concurrency limit, admission queue with timeout, per-account RPM/TPM quotas, and daily/monthly token hard stops in UTC.
- **Retry and cooldown handling on the same account only.** Retries on HTTP 429/503 respect `Retry-After` and an end-to-end time budget. A cooldown prevents hammering a rate-limited account. When a provider label has more than one active account, the cooldown applies to the limited account only. No other account is tried during the same request.
- **Live observability dashboard.** React + TypeScript + Tailwind + shadcn-style components + Recharts + Lucide icons. Server-Sent Events (`/api/events`) refresh the dashboard every 2 seconds with no tight polling loops and no external CDNs or web fonts.
- **Monitoring built on facts, not guesses.** Provider-published limits appear only if you entered them; observed usage comes from real recorded traffic; estimated limits are always `null`.
- **Request history and export.** Metadata-only history (never prompts or completions) with filters, pagination, and CSV/JSON export.
- **Hermes helper page.** Shows the exact base URL, active model ID, masked gateway key, and lets you explicitly reveal/copy the local gateway key or run a real test request. It never edits Hermes configuration.
- **Desktop launcher and CLI.** `scripts/tokenrouter-ctl` controls the systemd user service, opens the dashboard with a one-time launcher ticket, toggles login autostart (off by default), creates backups, and shows logs. A desktop entry and custom icons are installed for the application menu. The desktop window has a tray icon with gateway state and quick actions, closes to the tray, and shows a local error page with **Start gateway** when the gateway is unreachable. The installer also adds a convenience link at `~/.local/bin/tokenrouter-ctl` when that path is free.
- **Desktop notifications.** The desktop app sends a system notification when the gateway stops unexpectedly, a provider enters cooldown or error, or an account reaches a hard stop. It polls `/api/monitoring` every 15 seconds with the gateway key and only reads data. The tray menu has a **Mute notifications** check item to pause alerts until you unmute or restart the app. A stop started from the tray does not send an alert.
- **Consistent backups.** `tokenrouter-ctl backup` uses SQLite's online backup API to snapshot `data.db` alongside the key files and restore instructions into a mode-600 archive.

---

## Architecture

```
                         ┌──────────────────────────────────────────────┐
  Browser (dashboard) ──▶│  http://127.0.0.1:4000  (FastAPI + Uvicorn)  │
  cookie session + CSRF  │                                              │
                         │  /            React SPA (built static files) │
                         │  /api/*       dashboard, accounts, history,  │
                         │               monitoring, Hermes, system     │
                         │  /api/events  Server-Sent Events every 2s    │
  Hermes / OpenAI client │  /v1/*        OpenAI-compatible gateway      │
  Bearer gateway key ───▶│        │                                     │
                         └────────┼─────────────────────────────────────┘
                                  ▼
                         ┌──────────────────────────┐
                         │ GatewayEngine            │
                         │ • active-account only    │
                         │ • queue / RPM / TPM      │
                         │ • hard stops, retries    │
                         │ • cooldowns              │
                         └────────┬─────────────────┘
                                  │ HTTPS, decrypted upstream key
                                  ▼
                         Upstream provider API
                         POST {base_url}/chat/completions

  Local storage: SQLite (WAL) in $TRCC_HOME  ·  Fernet key in master.key
  Process supervision: systemd user unit tokenrouter-command-center.service
```

| Layer | Technology |
| --- | --- |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, shadcn/ui-style components on Radix primitives, Recharts, Lucide icons, `sonner` toasts, Fontsource variable fonts bundled locally |
| Backend | Python 3.10+, FastAPI, Uvicorn, httpx (async upstream client), Pydantic v2 |
| Storage | SQLite in WAL mode (`data.db`), single connection guarded by a lock |
| Cryptography | `cryptography` Fernet authenticated encryption for upstream API keys (`master.key`); SHA-256 hashes of session and ticket tokens at rest |
| Live updates | Server-Sent Events (`GET /api/events?minutes=…`), 2-second interval |
| Supervision | systemd user service `tokenrouter-command-center.service` listening on `0.0.0.0:4000` (LAN gated in the app) |
| Tests | pytest with FastAPI test client and injected `httpx.MockTransport`; no real provider calls |

The backend modules under `backend/app/` are:

- `config.py` — constants, paths (`TRCC_HOME` override), gateway URL.
- `database.py` — SQLite schema (version 1), WAL setup, file permission hardening, `backup_to`.
- `security.py` — `CryptoBox` (Fernet), key file loading/creation, session + login-ticket helpers, constant-time comparisons, redaction/masking.
- `settings.py` — validated settings store and defaults.
- `deps.py` — dashboard session/Bearer auth, mutation CSRF/same-origin checks, gateway Bearer auth.
- `gateway.py` — `GatewayEngine`: admission queue, limits, hard stops, retries, cooldown, upstream proxying, SSE relay, health scheduler.
- `metrics.py` — dashboard series/stats, monitoring snapshots, history queries/export, Hermes info.
- `api.py` — FastAPI routes for `/api/*`, `/v1/*`, `/healthz`.
- `proxy_check.py` — isolated proxy pool probe job used by **Test & clean** (no gateway or account traffic; atomic keep/remove result).
- `proxy_recheck.py` — automatic proxy re-check after cooldown (probes due proxies through the neutral check URL; a pass resets the row, a fail restarts the cooldown).
- `local_llm.py` — separate local LLM gateway (`/local/v1`) and control API (`/api/local-llm`): launch-time model refresh and check, device max-token scan, reasoning effort detection, OpenAI-compatible chat proxy (normal and stream), request recording.
- `fans.py` — Linux hwmon fan discovery and manual/automatic control routes (`/api/fans`); reports the one-time permission helper when pwm controls are read-only.
- `scripts/install-fan-permissions` — one-time root helper setup (narrow udev rule for hwmon `pwmN`/`pwmN_enable` ownership).
- `main.py` — app factory, lifespan (gateway start/stop, 30-second heartbeat, proxy re-check, local LLM launch refresh), middleware (TrustedHost, security headers, CSP), exception handlers, SPA static serving.

---

## Requirements

- **Linux with systemd user services** (the installer targets Arch-based systems via `pacman`; other distributions are supported if the tools below are present).
- **Python 3.10+** with `venv` and SQLite support (standard library `sqlite3`).
- **Node.js 18+ and npm** (Node 20+ recommended) to build the frontend.
- **curl** and **tar** for the installer and `tokenrouter-ctl`.
- **Desktop window libraries** (optional): PyGObject (`python-gi`), GTK 3, and WebKit2GTK 4.1 (Arch names `python-gi gtk3 webkit2gtk-4.1`). Notifications use the desktop's standard notification service. Without these libraries, the CLI and browser dashboard still work and `tokenrouter-ctl app` falls back to the browser.
- Optional but recommended desktop tools: `rsvg-convert` (icon rasterization fallback), `desktop-file-validate` (launcher validation), `update-desktop-database`, `gtk-update-icon-cache`, `kbuildsycoca6` (desktop/icon cache refresh).
- **`uv`** is used automatically when available for faster virtualenv creation and dependency installation; otherwise the installer falls back to `python3 -m venv` and `pip`.
- No provider API key or account is bundled. You supply your own upstream provider base URL, model, and API key during first-run setup. No API base URL is pre-filled with an unverified endpoint.

`TRCC_SKIP_PACMAN=1 ./install.sh` skips the system package installation step entirely.

---

## Installation

### AppImage (one file)

Run the AppImage file. On first run it checks the system, copies the app to `~/Applications/tokenrouter-command-center`, installs Python dependencies with the bundled `uv`, creates the desktop launcher and systemd user service, starts the app, and opens it. No Node.js build is needed because the dashboard is prebuilt. If Ollama or a local model is missing, setup starts automatically: it downloads a user-local Ollama runtime (about 1.8 GB), starts it, pulls a small default model (`qwen2.5:0.5b`, about 400 MB), and adds it as an active local account. The **Local AI** page also has a one-click setup button with progress, so local use needs no provider, model alias, or API key. Build a new AppImage and source archives (`.tar.gz` and `.zip`) with:

```bash
packaging/build-appimage.sh
```

The default output folder is `~/Documents/TokenRouter-Command-Center/`. It also holds `SHA256SUMS` and `GIT_DESCRIPTION.md`, a short repository description for Git hosting.

### Source installer

From the project directory (the repository root that contains `install.sh`):

```bash
chmod +x install.sh uninstall.sh scripts/tokenrouter-ctl
./install.sh
```

The installer is idempotent and safe to re-run for upgrades or repairs. It performs these steps and prints a status line for each:

1. **System check and dependencies.** Detects the OS and checks for `python3` (including `venv` and `sqlite3`), `node`, `npm`, `sqlite3`, a C toolchain (`base-devel`), `curl`, `tar`, and `systemctl`. Only genuinely missing packages are installed with `sudo pacman -S --needed --noconfirm`, and only from the set `python`, `nodejs`, `npm`, `sqlite`, `base-devel`. On non-Arch systems the installer prints per-package guidance instead of running another package manager and continues if the required tools already exist. It never installs packages when everything needed is already present. It also checks that the optional desktop window libraries are importable and warns when they are missing.
2. **Application directory.** If you run `install.sh` from somewhere else, the project is copied to `~/Applications/tokenrouter-command-center`, excluding `.venv`, `node_modules`, `dist`, `__pycache__`, `.pytest_cache`, `test-results`, `data`, and `.git`; installation continues from the target directory. If you run it from the installed directory, it works in place.
3. **Python environment and backend dependencies.** Reuses a healthy `.venv` when it matches the current Python version and location; rebuilds it if missing, broken, or tied to a different Python. Prefers `uv venv --python python3 .venv` and `uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt`, falling back to `python3 -m venv` and pip (booting `pip` with `ensurepip` if needed).
4. **Frontend build.** Runs `npm ci` when `frontend/package-lock.json` exists (otherwise `npm install`), then `npm run build`, and verifies `frontend/dist/index.html` exists.
5. **Backend verification and data directory.** Imports `backend.app.main:app` with the new virtualenv (which creates missing schema/key files if this is a first run and never overwrites existing data), verifies the data directory is mode `700`, and tightens existing `data.db*`, `master.key`, `gateway.key`, and `launcher.key` files to mode `600`.
6. **systemd user service.** Writes `~/.config/systemd/user/tokenrouter-command-center.service` with absolute paths, `TRCC_HOME`, and the Uvicorn command bound to `0.0.0.0:4000`; runs `systemctl --user daemon-reload`; and runs `systemctl --user restart tokenrouter-command-center.service`. The service is started but **not enabled**: autostart stays disabled by default, and the installer never calls `enable`. It waits up to 20 seconds for `http://127.0.0.1:4000/healthz`; on failure it prints recent logs and the `journalctl` command to follow them.
7. **Icons and desktop launcher.** Installs the SVG icon to `~/.local/share/icons/hicolor/scalable/apps/tokenrouter-command-center.svg` and the 256×256 PNG to `~/.local/share/icons/hicolor/256x256/apps/tokenrouter-command-center.png`; installs `~/.local/share/applications/tokenrouter-command-center.desktop` with Start/Stop/Restart Gateway and Enable/Disable Login Autostart actions; validates the desktop entry with `desktop-file-validate` when available and checks that its launcher target is executable; refreshes desktop/icon caches when the tools exist (cache errors are non-fatal). It creates the convenience symlink `~/.local/bin/tokenrouter-ctl` only when that path is free or already points to this app, and leaves other files unchanged.
8. **Summary.** Prints the install location, data directory, dashboard URL, gateway URL, launcher name, CLI link, how to open the dashboard, and current autostart state. No browser is opened automatically and no secrets are printed.

**Packaging decision: install-only.** The app is installed per user under the home directory, with a user systemd service, user data, and user keys. There is no system package or PKGBUILD. A system package would need different paths and a different service model, so this decision can be reviewed after the native desktop UI stage.

### What gets installed where

| Item | Path |
| --- | --- |
| Application | `~/Applications/tokenrouter-command-center` |
| Data directory (`TRCC_HOME` override) | `~/.local/share/tokenrouter-command-center` |
| SQLite database | `~/.local/share/tokenrouter-command-center/data.db` (+ WAL sidecars) |
| Fernet master key | `~/.local/share/tokenrouter-command-center/master.key` |
| Gateway API key | `~/.local/share/tokenrouter-command-center/gateway.key` |
| Launcher ticket key | `~/.local/share/tokenrouter-command-center/launcher.key` |
| Backups | `~/.local/share/tokenrouter-command-center/backups/` |
| systemd unit | `~/.config/systemd/user/tokenrouter-command-center.service` |
| Desktop entry | `~/.local/share/applications/tokenrouter-command-center.desktop` |
| CLI link (if free) | `~/.local/bin/tokenrouter-ctl` -> app `scripts/tokenrouter-ctl` |
| Icons | `~/.local/share/icons/hicolor/{scalable,256x256}/apps/tokenrouter-command-center.{svg,png}` |

The unit path (`~/.config/systemd/user/tokenrouter-command-center.service`) matches the fixed path the backend inspects for autostart state.

### Upgrading

Re-run `./install.sh` from the new source tree. It copies updated project files to the install location (keeping `.venv`, `node_modules`, `dist`, and data), refreshes dependencies, rebuilds the frontend, preserves data and keys, rewrites the unit, restarts the service, and keeps your existing autostart preference.

---

## First run

1. **Open the dashboard.**
   - Click **TokenRouter Command Center** in your application menu, or
   - run `~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl open`, or
   - visit `http://127.0.0.1:4000` and sign in with the local gateway key.
   - `tokenrouter-ctl open` reads `launcher.key` and requests a one-time login ticket behind the scenes (valid 120 seconds, single use), then opens `/auth?ticket=…`. The dashboard exchanges the ticket for an HttpOnly session cookie (24 hours) and redirects to the dashboard.
   - For manual sign-in, the gateway key is in `~/.local/share/tokenrouter-command-center/gateway.key`. Displaying it with `cat` in a private terminal is the only way to read it outside the Hermes page. Never share it or paste it into untrusted tools.
2. **Add your upstream account** on the **Accounts** page (or via `POST /api/accounts`):
   - **Name** — a label for your own reference.
   - **Provider** — optional. Leave it empty to use `Local` for local endpoints or `Custom` for remote endpoints. It is a label used for grouping, monitoring, and cooldown scope. One active account on a provider label gets a provider-wide cooldown; several active accounts on one provider label get per-account cooldowns.
   - **Base URL** — the OpenAI-compatible base URL from your provider, for example the URL prefix under which `/chat/completions` is served. The field is intentionally blank and never pre-filled. `https://` is required for remote hosts; plain `http://` is accepted only for `127.0.0.1`, `localhost`, and `::1`. Embedded credentials, query strings, and fragments are rejected; a trailing slash is stripped.
   - **Model** — the model ID used for requests, for example a local Ollama model name or the exact model ID your provider documents.
   - **API key** — your upstream provider key. It is encrypted immediately and is write-only from then on. Editing an account with a blank key keeps the existing key.
   - **Proxy (optional)** — choose a connection route: **Direct connection** (default), **Manual proxy URL**, **Auto pool (rotate on failure)**, or **Tor routing (127.0.0.1:9050)**. For a manual proxy, enter a real URL such as `http://user:pass@proxy.example.com:8080`; editing with a blank URL keeps the stored proxy. Auto pool uses the list on the **Proxy Pool** page. Tor uses the local Tor SOCKS endpoint.
   - **Optional limits** — per-account RPM/TPM quotas, daily/monthly token hard stops, and user-entered provider-published limits with a source note (all optional).
3. **Test the account.** Use **Test** on the Accounts page (or `POST /api/accounts/{id}/test`). This sends one short real chat completion through the configured account (`max_tokens=8`) and records it in history as kind `test`. It counts toward provider usage and your own daily/monthly hard-stop tallies.
4. **Activate accounts.** Every new enabled account joins the active rotation automatically. Use **Activate** to add an inactive account back to the rotation, or **Deactivate** to remove it. Activating a disabled account returns `409` ("Enable the account before activating it."). If no active account remains, gateway requests return `503 no_active_account`.
5. **Open the Hermes page** to see the gateway base URL (`http://127.0.0.1:4000/v1`), active model ID, and to reveal/copy the local gateway key. Run **Test** there to send a short real completion through the normal active-account path.
6. **Optionally enable login autostart** on the Settings page (or with `tokenrouter-ctl autostart on`). It is off by default.

Weights and measures for upstream limits are yours to supply: the app never invents RPM/TPM limits, never calls an unverified API URL, and never estimates limits.

---

## Routing policy and terms compliance

TokenRouter Command Center spreads requests across **all enabled active accounts**:

- **Multiple active accounts.** Any number of accounts can have `is_active = 1`. For the gateway to send traffic to an account, it must also be enabled (`is_active = 1 AND enabled = 1`). Every new enabled account joins the rotation automatically; **Deactivate** or disabling removes it. Activating an inactive account adds it back without clearing the others.
- **Round-robin per request.** Each new request is sent to the next enabled active account in account-ID order, so traffic is shared evenly. One request stays on its selected account for all retries; the account is never changed mid-request.
- **Hard stops and skipped accounts are local.** Per-account daily and monthly token limits (UTC day and UTC calendar month, computed from completed requests of every kind) are hard stops. If the next account in the rotation is over a hard stop, the gateway picks the next active account that is under its limits; if every active account is over a limit, the request fails with HTTP 429 `account_quota_exhausted` and `Retry-After` until reset.
- **Retries stay on the same account.** HTTP 429 and 503 responses from the upstream provider may be retried (bounded by `max_retries`) against the same account only. A cooldown applies to the provider label when it has one active account, or to the limited account when the provider label has several active accounts. New requests skip a cooling account and fail fast only when no active account is available.
- **No quota pooling or invented limits.** Limits remain per account and are never added together. Provider-published limits are only the values you enter plus rate-limit headers the provider actually returns. Base URLs are never hard-coded to an unverified endpoint, and the app never estimates provider limits.
- **Compliance is your responsibility.** You are responsible for configuring only accounts and API keys you are authorized to use and for complying with your provider's terms of service, acceptable-use policies, rate limits, and quota rules. This tool does not create accounts, does not bypass provider rate limits or access controls, does not disguise traffic, and does not scrape or share free-tier quotas. It simply stops and informs you when limits are reached.

---

## Security model

TokenRouter Command Center is a single-user local tool. The intended trust boundary is your operating-system user account on this machine.

### Network exposure

- The service listens on `0.0.0.0:4000` so LAN access can be turned on without a restart. `LanAccessMiddleware` rejects every non-loopback client with HTTP 403 until **Allow local network access** is turned on in Settings on this computer. The flag is held in memory only and resets to off after every service restart; it is never written to the database.
- While LAN access is on, a non-loopback request is accepted only when its `Host` header is a current local IPv4 address, the machine hostname, or `<hostname>.local`; other host headers get HTTP 400 (DNS-rebinding protection). Loopback clients still accept only `127.0.0.1`, `localhost`, and `testserver` host headers. Non-loopback clients cannot change the LAN switch.
- LAN traffic is plain HTTP (no TLS). Login is still required: the dashboard uses the gateway key to create a session cookie, and `/v1` needs the Bearer gateway key. Turn LAN access on only on networks you trust, and check that your firewall allows TCP port 4000 (for example, add a UFW rule for 4000/tcp).
- There is no CORS wildcard and no CORS permissive configuration; the browser UI is same-origin only.
- The FastAPI docs endpoints (`/docs`, `/redoc`, `/openapi.json`) are disabled.
- Responses carry security headers: `Content-Security-Policy` (self-only assets, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and a restrictive `Permissions-Policy`.

### Credentials

- **Upstream provider API keys** are encrypted at rest with Fernet (`security.CryptoBox`) using the key in `master.key`. They are write-only from the client's point of view: no API response ever returns them, the UI shows only the fixed mask `••••••••••••`, and keys are not placed in URLs, frontend storage, logs, errors, or exports. The key is decrypted only at the moment of an upstream call. Losing `master.key` makes stored upstream keys unrecoverable (see [Backup and recovery](#backup-and-recovery)).
- **Proxy URLs** (including any username and password) are encrypted at rest with the same Fernet key. The API returns only `proxy_enabled`, `proxy_configured`, and a sanitized `proxy_display` (`scheme://host:port`). Proxy URLs and credentials are never returned by the API or written to SQLite in plain text.
- **Gateway key** (`trcc_…`, stored in `gateway.key`) is a separate local credential, distinct from every upstream key. It authenticates `/v1/*` requests and dashboard API Bearer requests, and doubles as the manual dashboard login key. It is returned in raw form only by `POST /api/hermes/key` to an authenticated dashboard session (explicit reveal/copy on the Hermes page), with `Cache-Control: no-store`. It is never placed in URLs, logs, or unauthenticated responses.
- **Launcher key** (`trl_…`, stored in `launcher.key`) is used only by `tokenrouter-ctl open` to request a one-time dashboard login ticket. The CLI sends it to `/api/auth/ticket` through curl's stdin configuration so it does not appear in process arguments, and never prints it.
- **One-time launcher tickets** are random tokens valid for 120 seconds, stored only as SHA-256 hashes, and consumed atomically on first exchange (`POST /api/auth/exchange`). The resulting browser session does not put the session token in the URL after the `/auth` route exchanges the ticket.
- **Dashboard sessions** are random tokens stored only as SHA-256 hashes in SQLite with a 24-hour TTL. The cookie `trcc_session` is `HttpOnly`, `SameSite=Strict`, `Path=/`. It is not marked `Secure` because the service is plain HTTP on loopback.
- **CSRF and same-origin protection for mutations.** State-changing `/api/*` requests authenticated by cookie must send `X-TRCC-CSRF: 1`; if an `Origin` header is present, its host must match the `Host` header. Requests authenticated by `Authorization: Bearer <gateway key>` are not cookie-authenticated and do not need the CSRF header.
- **Constant-time comparisons** are used for gateway, launcher, ticket, and login-key checks.

### Files, logs, and data minimization

- Data directory mode `700`; `data.db` (and `-wal`/`-shm`), `master.key`, `gateway.key`, `launcher.key`, and backup archives mode `600`; `backups/` mode `700`. The systemd unit sets `UMask=0077` as an additional guard.
- The systemd unit also sets `NoNewPrivileges=true` and `PrivateTmp=true`.
- **No prompts or completions are stored.** Request history records metadata only: timestamps, kind, model, provider, account snapshot, duration, status, token counts, attempt counts, error text/codes, and a client-disconnect flag. Request and response bodies pass through memory and are not written to SQLite or logs.
- **Logging is metadata-only.** Uvicorn access logging is disabled (`--no-access-log`); application logs contain statuses and events, not bodies, headers, or keys. Provider error messages are sanitized and truncated before storage or return, with redaction of `Bearer …`, `trcc_…`, `trl_…`, `sk-…`, and control characters.
- Upstream redirects are not followed (`follow_redirects=False`), so credentials are not forwarded to redirect targets.
- Backups contain `master.key`, `gateway.key`, `launcher.key`, and the encrypted database: treat backup archives as secrets.

### Local trust boundary

Anyone who can read your data directory or use your OS session can read the key files and call the gateway; file permissions and full-disk encryption are your first line of defense. Do not expose port 4000 through a reverse proxy, tunnel, or firewall rule. Do not share the gateway key or backup archives.

---

## Settings reference

Settings are editable on the **Settings** page or through `GET /api/settings` and `PUT /api/settings` (partial updates allowed; validation errors return `400` with a clear message). Defaults:

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `gateway_rpm_limit` | `20` | 1–100000 | Maximum request starts per rolling 60-second window across the gateway (each retry attempt also consumes RPM capacity). |
| `gateway_tpm_limit` | `0` | 0–2000000000 | Completed tokens allowed per rolling 60-second window; `0` means unlimited. Admission requires current rolling tokens to be below the limit. |
| `gateway_concurrency` | `2` | 1–64 | Maximum gateway requests in flight at once, including retries and streaming responses. |
| `request_timeout_seconds` | `120` | 1–900 | End-to-end budget per request measured from arrival, covering queueing and retries; also used for upstream read/write/pool timeouts (connect timeout capped at 10s). |
| `queue_timeout_seconds` | `30` | 0.1–300 | Maximum time a request may wait in the admission queue before failing with `429 queue_timeout`. |
| `max_retries` | `2` | 0–5 | Number of retries after the first upstream attempt for HTTP 429/503 responses. |
| `retry_base_delay_seconds` | `1.0` | 0.01–30 | Base for exponential backoff when the provider sends no `Retry-After`. |
| `retry_max_delay_seconds` | `30.0` | 0.05–300 | Cap for exponential backoff; must be greater than or equal to the base delay. |
| `retry_after_max_wait_seconds` | `10.0` | 0–300 | Maximum provider `Retry-After` delay that will be honored for a retry. |
| `provider_cooldown_seconds` | `30.0` | 1–3600 | Minimum cooldown applied to a provider after giving up on a 429/503 request. |
| `health_check_interval_seconds` | `0` | 0, or 30–86400 | Disabled at `0` (default). Any non-zero value must be at least 30 seconds; see [Health checks](#health-checks). |

Values are validated (integers where declared, finite floats, no booleans or unknown keys) and persisted in the `settings` table. The health scheduler is woken immediately when settings change.

### Per-account limit fields

| Field | Purpose |
| --- | --- |
| `quota_rpm` | Local per-account request-starts ceiling per rolling 60 seconds. `null` = no local ceiling. |
| `quota_tpm` | Local per-account completed-tokens ceiling per rolling 60 seconds. `null` = no local ceiling. |
| `daily_token_limit` | Hard stop: maximum completed tokens for this account per UTC day across all completed requests (all kinds). `null` = disabled. |
| `monthly_token_limit` | Hard stop: maximum completed tokens for this account per UTC calendar month across all completed requests (all kinds). `null` = disabled. |
| `provider_rpm_limit`, `provider_tpm_limit`, `provider_limit_source` | Informational "provider-published" limits that you enter manually, with the source/screenshot/plan note. These are displayed in Monitoring and never invented or fetched. They are not used as local admission ceilings. |

---

## Gateway limits, retries, and cooldowns

The OpenAI-compatible gateway is served at `/v1`. Both `/v1/models` and `/v1/chat/completions` require `Authorization: Bearer <gateway key>`; upstream provider keys are never accepted there and the gateway key is never forwarded upstream (the decrypted key of the selected account is used for the upstream call).

### Request validation and account resolution

1. The JSON body must be an object with a non-empty string `model`, a non-empty list `messages`, and `stream` as a boolean if present. Invalid bodies return OpenAI-style errors (`{"error": {"message", "type", "param": null, "code"}}`) and are not recorded.
2. The gateway picks the next enabled active account (`is_active = 1 AND enabled = 1`) in round-robin order, skipping accounts over a daily or monthly hard stop. If none exists it returns `503 no_active_account` without recording a request.
3. Accepted model values are the exact upstream model IDs of active accounts. An explicit model only uses accounts configured with that model. Anything else returns `404 model_not_found` without recording. The upstream request always uses the selected account's configured model ID. For compatibility, the old alias `deepseek-free` still selects any active account.
4. `/v1/models` lists each different upstream model ID from active accounts. It does not add a synthetic model alias.

### Admission control

Before any upstream call, the request is recorded as pending and admitted through the gateway queue, which enforces:

- `gateway_concurrency` — in-flight slot held for the whole request, including retries and streaming.
- `gateway_rpm_limit` — rolling 60-second count of request starts (including retry attempts).
- `gateway_tpm_limit` — when greater than 0, admission waits until completed tokens in the rolling 60-second window are below the limit.
- Per-account `quota_rpm` / `quota_tpm` when not `null`, using the same rolling 60-second windows.
- `queue_timeout_seconds` — if capacity does not become available before the queue deadline, the request fails with `429 queue_timeout` and a human-readable reason (for example, "Queued 30s: gateway RPM limit 20/min reached"). `Retry-After` is included on 429/503 responses.

Waiting requests use condition variables/events rather than CPU polling, and every request releases its slot on success, failure, timeout, or cancellation.

### Hard stops

Before queueing (and again before any upstream call), the engine checks the selected account's daily and monthly token limits:

- **Daily** — sum of input + output tokens of completed requests for that account whose arrival timestamp falls in the current UTC day.
- **Monthly** — the same over the current UTC calendar month.
- All request kinds count (`gateway`, `hermes_test`, `test`, `health`).

Account selection skips accounts that are already over a limit. If the selected account reaches its limit before the upstream call, the request fails with `429 account_quota_exhausted`, a clear message including used/limit and reset time, and `Retry-After` seconds until reset. No upstream call is made and the request row is recorded as failed. If every active account is over a limit, the selected account's quota error is returned. Limits reset automatically at 00:00 UTC (day) or the first day of the next UTC month.

### Cooldown scope

Each provider label has cooldown state persisted in `provider_state` and mirrored in memory. When the label has several active accounts, each account has its own API key, so rate limits usually apply per key. In that case the cooldown is scoped to the limited account and does not block the other accounts of that label.

- A retry sets the cooldown for the account until the retry delay elapses; the owning request sleeps inside its own slot while other requests skip that account. With only one active account on the provider label, the provider label itself is cooled down and new requests fail fast.
- Giving up after a 429/503 sets the cooldown to `max(Retry-After or 0, provider_cooldown_seconds)`.
- While the account cooldown is active, new requests skip that account. While the provider cooldown is active, new requests fail fast without an upstream call: HTTP 429 with code `provider_cooldown` after a 429 cooldown, or HTTP 503 with code `provider_cooldown` after a 503 cooldown (message includes provider or account name, remaining seconds, and the HTTP status that triggered it, and states that no other account was retried).
- A successful request clears the cooldown of its account. Automatic expiry is also evaluated on each request.
- You can clear a cooldown manually from Monitoring or with `POST /api/monitoring/providers/{provider}/clear-cooldown` (an explicit admin action). This clears the provider cooldown and all account cooldowns for that provider.

### Retries, backoff, and errors

- **HTTP 429 and 503 are retried**, always on the same account, up to `max_retries` retries after the first attempt. **Tor-mode connection failures** are the one other retryable case: when the Tor SOCKS port is listening but the circuit to the provider fails or its handshake times out (Tor-mode connect/TLS timeout is 30 seconds instead of 10), the attempt is retried on a fresh Tor circuit, up to 3 attempts within the remaining `request_timeout_seconds` budget. All other network errors, timeouts, and upstream statuses are never retried (avoiding duplicate side effects).
- If the provider sends `Retry-After` (seconds as integer/float or an HTTP-date), the delay is that value; the retry is attempted only when the delay is at most `retry_after_max_wait_seconds` and fits within the remaining `request_timeout_seconds` budget from request arrival. Without `Retry-After`, delay is `min(retry_max_delay_seconds, retry_base_delay_seconds × 2^(attempt−1))`. If the delay does not fit, the gateway gives up without retrying.
- Each actual upstream HTTP attempt has its own `upstream_attempts` row; the request's `attempts` count equals the number of upstream attempts.
- When retries are exhausted or not allowed, the client receives the upstream 429/503 status with a clear message stating how many attempts were made, the cooldown/`Retry-After`, and that no other account was tried. Error codes distinguish rate limiting (`provider_rate_limited`, or `rate_limit_after_retries` after retries) from unavailability (`provider_unavailable`, or `service_unavailable_after_retries`). A `Retry-After` header is included.
- Other upstream statuses:
  - `401`/`403` → `502 upstream_auth_failed` with guidance to update the API key in Accounts (never echoing the key).
  - Request errors such as `400`, `404`, `409`, `422` → the same status with code `upstream_<status>` and the provider's sanitized `error.message` (max ~400 characters) or a generic message.
  - Other `5xx` → `502 upstream_error`.
  - Timeout → `504 upstream_timeout`; network/transport failure → `502 upstream_unreachable`.
  - Failure to decrypt the stored account key → `502 key_decryption_failed` without an upstream call.
- **Streaming (`"stream": true`)** is relayed in real time as `text/event-stream` (`Cache-Control: no-cache`, no buffering). The upstream request forces `stream_options.include_usage = true` (preserving other `stream_options`) so usage can be recorded; the gateway relays upstream bytes unchanged and watches for `usage` data and the terminating `[DONE]` event. A stream that ends before `[DONE]` is recorded as `502 stream_incomplete`. If the client disconnects, the request is recorded as `499 client_disconnected` and the slot is released.
- Error responses from `/v1` use the OpenAI error object shape: `{"error": {"message": str, "type": str, "param": null, "code": str}}`.

### Account and provider status updates

Successful requests mark the account `connected` and update last-success timestamps, last status, last latency, and provider state. Final 429/503 failures mark the account `rate_limited`; other upstream failures mark it `error`. Local blocks (cooldown, quota, queue timeout) record the request but do not overwrite the account's last upstream status. Rate-limit response headers actually returned by the provider (`x-ratelimit-*`, `ratelimit-*`, `retry-after`, up to 20 keys) are saved as JSON in `provider_state` for display in Monitoring.

On startup, pending requests/attempts left from an unclean shutdown are recovered as failed (`502 interrupted`). On clean startup, the rolling RPM/token windows and persisted cooldowns are reloaded from SQLite. The health-check schedule starts after the first interval, not at startup.

---

## Metrics and monitoring definitions

Everything below is computed from local SQLite records, live engine counters, or headers the provider actually returned. Nothing is estimated unless explicitly labeled "Estimated uptime".

### Dashboard stats and charts

Dashboard stats and chart buckets cover **completed requests** (`status > 0`) whose arrival timestamp falls in the selected range (bucket-aligned). Pending or in-flight requests are excluded from the historical tiles and appear in the live active/queued counters instead.

| Metric | Definition |
| --- | --- |
| Total requests | Count of completed requests in the selected range, all kinds. |
| Successful requests | Completed requests with `ok = 1` (upstream 2xx and, for streams, `[DONE]` seen). |
| Failed requests | Completed requests with `ok = 0` (upstream errors, timeouts, queue/hard-stop/cooldown rejections, client disconnects). |
| Success rate | `successful_requests / total_requests × 100` over the selected range; `null` when there are no completed requests (displayed as "—", never fabricated). |
| HTTP 429 errors | Completed requests whose final status is 429. |
| HTTP 5xx errors | Completed requests whose final status is 500–599. |
| Input / output / total tokens | Sums of provider-reported usage on completed requests. Total = input + output. Missing usage counts as 0; tokens are never estimated. |
| Average response time | Mean `duration_ms` of completed requests, measured from request arrival to completion (includes queue wait, retry waits, and streaming duration). `0` when there are no requests. |
| Current requests/min | Completed requests with `finished_at` within the last 60 seconds (rolling, independent of the selected range). |
| Current tokens/min | Sum of input + output tokens of completed requests with `finished_at` within the last 60 seconds. |
| Active requests | Requests currently in flight in the gateway engine. |
| Queued requests | Requests currently waiting in the admission queue. |
| Estimated uptime | See below. |
| Uptime (runtime) | Seconds since the current server process started (resets on restart). |
| Kind counts | Requests split into `gateway`, `hermes_test`, `test`, and `health` kinds. |

Charts (Recharts, animations off for live charts): requests over time, successful vs failed, input vs output tokens, HTTP 429 errors over time, response latency over time, and tokens per minute over time. Range presets and bucket sizes:

| Range | Bucket size | Points |
| --- | --- | --- |
| 5m | 5s | 60 |
| 15m | 15s | 60 |
| 1h | 60s | 60 |
| 24h | 900s (15m) | 96 |
| 7d | 7200s (2h) | 84 |
| 30d | 21600s (6h) | 120 |

Other `minutes` values (1–43200) use buckets of `minutes` seconds, giving roughly 60 points. Each bucket includes requests, successful, failed, 429 count, 5xx count, token sums, average latency, `tokens_per_minute = total_tokens × 60 / bucket_seconds`, and `requests_per_minute = requests × 60 / bucket_seconds`. Empty buckets are zero-filled.

### Estimated uptime

The backend records a heartbeat row every 30 seconds while the process is running (plus one at startup) and keeps 32 days of them. For the last 24 hours:

- `window_start = max(first_heartbeat_in_window, now − 24h)`
- `expected = floor((now − window_start) / 30) + 1`
- `estimated_uptime_pct = min(100, heartbeats_count / expected × 100)`, or `100.0` when no heartbeats exist in the window.

This is an estimate of **local gateway process liveness**, not provider uptime, network uptime, or an SLA. Restarts or machine sleeps that miss heartbeats lower the number. It is the only "estimated" value the dashboard shows and is always labeled as estimated.

### Monitoring page

`GET /api/monitoring` returns:

- `gateway_limits` — the current gateway settings.
- `estimated_limits` — always `null`. The accompanying `limits_policy` explains that limits are never invented or estimated.
- `providers` — one entry per provider label seen in accounts or provider state, with:
  - `status`: `available` (latest success is at least as recent as the latest failure), `degraded` (latest failure was a 429 or 503), `error` (other latest failure), `cooldown` (a provider cooldown is currently active), or `unknown` (no observations yet).
  - Cooldown remaining/until, last success/failure/status/error/latency, average latency of completed requests.
  - `current_rpm`: upstream attempts started in the last 60 seconds. `current_tpm`: completed tokens finished in the last 60 seconds.
  - `observed_max_rpm` and `observed_max_tpm`: the maximum number of attempts (respectively, completed tokens) found in **any** rolling 60-second window across all recorded data for that provider; `0` when there is none. These are computed over stored history, not a prediction of provider limits.
  - `enabled_accounts` / `total_accounts`.
  - `provider_published`: `{rpm, tpm, source}` taken only from user-entered account fields (first account that has them), or nulls.
  - `provider_reported_headers`: raw rate-limit headers returned by the provider and stored in `provider_state`, if any.
  - `status_counts`: counts of upstream attempt statuses (status `0` means network error/timeout).
  - `status_history`: the last 20 upstream attempts (time, status, duration, attempt number, account name, model, error).
  - `recent_errors`: the last 10 failed completed requests for the provider.
- `accounts` — one entry per account with identity/status fields, `configured`: `{rpm, tpm, daily_tokens, monthly_tokens}` (from `quota_rpm`, `quota_tpm`, `daily_token_limit`, `monthly_token_limit`), `provider_published`: `{rpm, tpm, source}`, `observed`: `{current_rpm (upstream attempts in the last 60s), current_tpm (completed tokens finished in the last 60s), observed_max_rpm, observed_max_tpm (rolling 60s maxima over stored history), daily_tokens, monthly_tokens (UTC), total_tokens, request_count, error_count, attempts}`, `hard_stop`: `{active, reason, resets_at}`, and `provider_cooldown_remaining_seconds`.
- `health_checks` — interval, enabled flag, `scope: "active_account"`, last run/status/error/success.

### What the numbers are **not**

- They are not GPU, CPU, memory, or server-load measurements. The app makes no GPU or host-load claims.
- They are not provider account balances or remaining free quotas. The provider would have to expose that; this app only knows what actually passed through the local gateway, what you entered, and headers the provider sent.
- `estimated_limits` is always `null`. No provider RPM/TPM ceiling is guessed or synthesized from traffic.
- `current_rpm`/`current_tpm` on the dashboard count completed requests; monitoring's provider/account `current_rpm` counts upstream attempts (which can be higher when retries occur). Both use rolling 60-second windows.
- Request history stores metadata only; prompt and completion content is never persisted, so the app cannot show or analyze message text.

---

## Update from git

The **Settings** page has a **Software update from git** card. It shows the current commit, branch, remote URL, latest remote commit, and new commits. It works only when the app runs from a git checkout (the app directory has `.git`) and the tracked files have no local changes.

| Endpoint | Auth | Purpose |
| --- | --- | --- |
| `GET /api/update/status` | Read | Local git state and last update job. Does not contact the remote. |
| `POST /api/update/check` | Mutation | Runs `git fetch origin` and returns the update state. |
| `POST /api/update/apply` | Mutation | Starts a background update. Returns `409` when the checkout is dirty, has local commits ahead of the remote, or an update is already running. Returns `started: false` when already up to date. |

Update steps:

1. Check that the checkout is a git work tree on a branch, with no tracked local changes.
2. Run `git fetch origin`, then `git merge --ff-only origin/<branch>` (or `origin/main` when that branch ref does not exist).
3. When `requirements.txt` changed, run `uv pip install --python <venv python> -r requirements.txt` (falls back to `<venv python> -m pip install -r requirements.txt`).
4. When files under `frontend/` changed (excluding `frontend/dist/`), run `npm ci` if `node_modules` is missing, then `npm run build`.
5. When the systemd user service is active, restart it after the update finishes. Set `TRCC_UPDATE_NO_RESTART=1` to turn this off. Without an active service the UI asks you to restart the app.

The `auto_update_from_git` setting (0 = off; 1 = on, default) turns on a background check every 6 hours. When on, a new remote commit is applied automatically if the checkout is clean. Configure the interval with `TRCC_UPDATE_CHECK_INTERVAL_SECONDS` (minimum 30, default 21600). Set `TRCC_UPDATE_APP_DIR` to point the updater at another checkout directory.

Release zip and AppImage installs do not include `.git`, so this card reports that the install is not a git checkout. A source install copied by `install.sh` keeps `.git` when the source directory had it.

## Health checks

Health checks verify active accounts with **real upstream requests** (a one-token completion, `max_tokens=1`). They are:

- **Disabled by default** (`health_check_interval_seconds = 0`).
- When enabled, the interval must be at least 30 seconds. The scheduler waits one interval before the first check (nothing is sent at startup), and re-reads the interval whenever settings change.
- Sent to the **next active account in the round-robin rotation** (`is_active = 1 AND enabled = 1`), so scheduled checks cover each active account in turn. If no active account exists, the check is skipped.
- **Recorded and counted:** each check is a real request of kind `health` in `requests` and produces normal upstream attempts. It counts toward dashboard statistics, history, gateway/account rolling usage, and the provider's own usage and any daily/monthly token hard-stop totals. Configure intervals with that in mind.
- Surrounded by the same normal gateway path: an ephemeral gateway key is not involved, but the path runs with normal model validation, cooldown checks, admission, and retry handling. When the upstream provider is cooling down, health checks cannot be sent to it either.
- Visible on Monitoring (`last_run_at`, `last_status`, `last_error`, `last_success_at`, plus provider `last_health_ok_at` and `health_failures` in state), and can be run on demand with **Run health check** / `POST /api/monitoring/health-check` (returns `{ran: false, result: null, message}` when there is no active account).

If you do not want extra real requests against your provider quota, leave the interval at `0`.

---

## Hermes integration

TokenRouter Command Center sits between Hermes and your upstream provider. Hermes talks only to the local gateway using the local gateway key, never to your upstream provider directly and never with your upstream provider key.

| Setting | Value |
| --- | --- |
| Base URL | `http://127.0.0.1:4000/v1` |
| Model | Active model ID shown on the Hermes page |
| API key | Your local gateway key (`gateway.key`, starts with `trcc_`) — **not** your upstream provider key |

> **The app does not modify Hermes configuration.** It never locates, edits, rewrites, or reloads Hermes configuration files. Everything below is a manual, user-performed change. Back up your Hermes configuration before editing it.

### Getting the gateway key

- **From the dashboard (recommended):** open the **Hermes** page and use the explicit reveal/copy control. This calls `POST /api/hermes/key` from an authenticated session and returns the key with `Cache-Control: no-store`. The key is not stored in browser storage.
- **From the file:** `cat ~/.local/share/tokenrouter-command-center/gateway.key` in a private terminal. Treat it like a password.

### Backup before editing Hermes

Locate your Hermes configuration file using Hermes' own documentation for your installation, then make a timestamped backup before changing anything:

```bash
# Replace with the actual path of your Hermes configuration file.
HERMES_CONFIG="$HOME/path/to/hermes/config"
cp -- "$HERMES_CONFIG" "${HERMES_CONFIG}.bak-$(date +%Y%m%d-%H%M%S)"
```

Keep the backup private (it may contain other provider keys) and verify you can restore it before making changes.

### Generic custom OpenAI-compatible provider setup

Exact option names depend on your Hermes version. In general:

1. Add a **custom OpenAI-compatible provider/model** entry (or edit the provider intended for this gateway), leaving your existing providers untouched.
2. Set the **base URL** to `http://127.0.0.1:4000/v1` exactly (path `/v1`, no trailing slash required).
3. Set the **API key** to the local gateway key from `gateway.key` (`trcc_…`).
4. Set the **model** to the active model ID shown on the Hermes page. The gateway sends requests round-robin across active accounts that use that model.
5. Save, restart or reload Hermes if its configuration requires it, and select that provider/model for the agent.
6. Make sure the TokenRouter Command Center service is running (`tokenrouter-ctl status`) and that your upstream account is enabled and active in the dashboard before sending traffic.

### Test the integration

- In the dashboard, the **Hermes** page shows the base URL, model alias, masked gateway key, first active account, active account count, and key file path. **Test** (`POST /api/hermes/test`) sends a short real completion (`max_tokens=16`) through the normal round-robin/alias path and records it as kind `hermes_test`.
- From a terminal using the placeholder `$TRCC_KEY`:

```bash
# Load the local gateway key into a shell variable (or paste it from the Hermes page).
TRCC_KEY="$(cat "$HOME/.local/share/tokenrouter-command-center/gateway.key")"

# 1. Check the gateway and available models.
curl -sS http://127.0.0.1:4000/v1/models \
  -H "Authorization: Bearer $TRCC_KEY"

# 2. Send a real chat completion through the active account.
curl -sS http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $TRCC_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "<active-model>",
    "messages": [{"role": "user", "content": "Reply with OK."}]
  }'

# 3. Optional: streamed completion (SSE relayed in real time as it arrives).
curl -sS -N http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $TRCC_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "<active-model>",
    "stream": true,
    "messages": [{"role": "user", "content": "Reply with OK."}]
  }'
```

Every real call above is recorded as a `gateway` request and consumes provider quota and local limits. Remember that the app never modifies Hermes configuration; if Hermes fails to connect, verify the URL ends in `/v1`, the key is the local gateway key, the service is running, and an account is active.

---

## Launcher, service control, and autostart

### Desktop launcher

The desktop entry is named **TokenRouter Command Center** and appears in your application menu. Its default action (`Exec=…/scripts/tokenrouter-ctl app`) opens the dashboard in a native desktop window (GTK 3 + WebKit2GTK 4.1, using the system web engine). The app checks `http://127.0.0.1:4000/healthz` every 5 seconds. If the gateway is not reachable, the window shows a local error page with **Start gateway** (runs `tokenrouter-ctl start`) and **Try again** buttons, and retries every 5 seconds. The dashboard stays available in a normal browser: use **Open in Browser** or `tokenrouter-ctl open`. If GTK or WebKit is missing, `app` falls back to the browser.

When a tray host is available (StatusNotifierItem over D-Bus, works on Wayland/Hyprland), the app shows a tray icon with the gateway state in its tooltip and this menu:

- Open (show the window; same as left click)
- Start gateway
- Stop gateway
- Open in browser (same as middle click)
- Gateway: Running / Gateway: Stopped (disabled state line)
- Quit

Closing the window hides it to the tray; the app keeps running until **Quit**. If no tray host is found, closing the window quits the app.

Right-click actions of the desktop entry:

- Open in Browser
- Start Gateway
- Stop Gateway
- Restart Gateway
- Enable Login Autostart
- Disable Login Autostart

### `scripts/tokenrouter-ctl`

Located at `~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl` (also on the desktop entry's command lines). It is a `set -euo pipefail` Bash script that drives the systemd user unit `tokenrouter-command-center.service`.

| Command | Behavior |
| --- | --- |
| `start` | `systemctl --user start` the unit, then wait up to 20 seconds for `http://127.0.0.1:4000/healthz`. On failure prints recent logs and the `journalctl` hint. |
| `stop` | `systemctl --user stop` the unit. |
| `restart` | `systemctl --user restart` the unit and wait for health. |
| `status` | Shows the unit file, systemd user bus, active state, autostart state, health probe result, dashboard URL, and data directory (informational; read-only). |
| `open` | If the service is not healthy, starts it (or restarts it if it is active but unhealthy) and waits for health. Reads `$TRCC_HOME/launcher.key`, requests a one-time ticket with `X-Launcher-Token` (sent via curl stdin config, never echoed), extracts `ticket` with Python's stdlib JSON, and opens `http://127.0.0.1:4000/auth?ticket=…` with `xdg-open` in the background. With `TRCC_NO_BROWSER=1`, prints only the URL to stdout and skips the browser. |
| `app` | Opens the dashboard in a native desktop window (`desktop/trcc_app.py`). Falls back to `open` when GTK 3 / WebKit2GTK 4.1 is missing. |
| `autostart on` | `systemctl --user enable tokenrouter-command-center.service` — starts at login. |
| `autostart off` | `systemctl --user disable tokenrouter-command-center.service`. |
| `autostart status` | Reports whether login autostart is on or off. |
| `backup` | Creates a consistent backup archive under `$TRCC_HOME/backups/` (see [Backup and recovery](#backup-and-recovery)). |
| `logs [-f\|--no-follow] [-n N\|--lines N] [lines]` | Shows `journalctl --user -u tokenrouter-command-center.service` logs. Default: follow the last 200 lines. Pass a line count (`logs 50`, `logs -n 50`, `logs --lines=50`), `--no-follow` to print and exit, or `-f` explicitly. |
| `help` | Usage summary. |

Environment variables respected by the CLI: `TRCC_HOME` (data directory and launcher key location; default `~/.local/share/tokenrouter-command-center`), `TRCC_NO_BROWSER=1` (with `open`), and `TRCC_HEALTH_TIMEOUT` (seconds to wait for health, default 20). The service reads `TRCC_HOME` from its unit environment, which `install.sh` sets to the data directory in use at install time.

### Autostart

- **Fresh installs leave autostart disabled.** `install.sh` starts the service with `systemctl --user restart` but never enables it.
- Enable or disable login autostart from **Settings** in the dashboard (backed by `GET /api/system/service` and `POST /api/system/autostart`) or with `tokenrouter-ctl autostart on|off`. Both use the same fixed systemd unit and action; nothing else is enabled.
- Autostart means the user service starts when your systemd user manager starts (normally when you log in). If you want it to start at boot without logging in, that is a system-level choice you can make separately with `loginctl enable-linger "$USER"`; the app and installer do not change lingering for you.
- `systemctl --user` requires a running systemd user manager (normally present in a graphical login session; in some SSH/container environments it is not). `tokenrouter-ctl` prints a clear error if the user bus is unavailable.

### Service unit

`install.sh` renders `packaging/tokenrouter-command-center.service.template` to `~/.config/systemd/user/tokenrouter-command-center.service` with absolute paths:

```ini
[Unit]
Description=TokenRouter Command Center - local AI gateway and dashboard
Documentation=file:@APP@/README.md

[Service]
Type=simple
WorkingDirectory=@APP@
Environment="HOME=@HOME@"
Environment="TRCC_HOME=@DATA@"
Environment="PYTHONUNBUFFERED=1"
ExecStart="@APP@/.venv/bin/python" -m uvicorn backend.app.main:app --host 0.0.0.0 --port 4000 --no-access-log
Restart=on-failure
RestartSec=3
TimeoutStopSec=15
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
```

`@APP@`, `@HOME@`, and `@DATA@` are replaced with the actual application, home, and data directories during installation.

---

## API reference

Base URL: `http://127.0.0.1:4000`. Interactive docs are intentionally disabled. All responses are JSON unless noted; errors are `{"detail": "..."}` for `/api/*` and `{"error": {"message", "type", "param": null, "code"}}` for `/v1/*`.

### Authentication types

| Label | How to authenticate |
| --- | --- |
| Public | No authentication. |
| Launcher | Header `X-Launcher-Token: <launcher.key>` (only `POST /api/auth/ticket`). |
| Session or Bearer | Dashboard session cookie `trcc_session` (from login/exchange) **or** header `Authorization: Bearer <gateway key>`. |
| Mutation | Session or Bearer **plus** CSRF rules: when authenticated by cookie, header `X-TRCC-CSRF: 1` is required, and a present `Origin` header must match `Host`. Bearer-authenticated requests do not need the CSRF header. |
| Gateway | Header `Authorization: Bearer <gateway key>` only. |

The local gateway key must never be placed in URLs; the only endpoint that returns it is `POST /api/hermes/key` after mutation authentication. To rotate the key without editing files, use **Login and gateway key** on the **Settings** page: the new key applies at once, gateway clients must switch to it, and other signed-in browsers are signed out.

### Gateway endpoints (`/v1`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/v1/models` | Gateway | OpenAI-compatible model list: `deepseek-free` plus the active upstream model ID when different. |
| `POST` | `/v1/chat/completions` | Gateway | OpenAI-compatible chat completions; supports `stream: true` (SSE relayed in real time). See [Gateway limits, retries, and cooldowns](#gateway-limits-retries-and-cooldowns). |

### Health and authentication endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/healthz` | Public | `{status: "ok", service: "tokenrouter-command-center", version, time}`. Used by the launcher/installer. |
| `POST` | `/api/auth/ticket` | Launcher | Creates a single-use login ticket: `{ticket, expires_in: 120}` with `Cache-Control: no-store`. `401` for a bad launcher token. |
| `POST` | `/api/auth/exchange` | Public (ticket in body) | Body `{ticket}`. Consumes the ticket, creates a 24-hour session, sets `trcc_session` cookie, returns `{ok: true, expires_at}`. `401` if invalid/expired/used. |
| `POST` | `/api/auth/login` | Public (key in body) | Body `{key}` = gateway key. Constant-time check; sets the same session cookie; returns `{ok: true, expires_at}`; `401 "Invalid gateway key"` on failure. |
| `POST` | `/api/auth/logout` | Mutation | Revokes the current session (if present) and clears the cookie; returns `{ok: true}`. |
| `POST` | `/api/auth/rotate-key` | Mutation | Body `{current_key, new_key}`. Checks the current key, validates the new key (4–128 chars, no spaces, different), writes `gateway.key` (0600), updates the in-memory gateway key, revokes other sessions, and returns `{ok: true, rotated_at, sessions_revoked, message}`. Gateway clients and new logins must use the new key at once. Never returns either key. |
| `GET` | `/api/auth/me` | Session or Bearer | `{authenticated: true, method: "session"\|"bearer", expires_at, key_file}`. |

### Account endpoints

Account objects returned by the API contain safe fields only: `id`, `name`, `provider`, `base_url`, `model`, `enabled`, `is_active`, `connection_status`, `last_status`, `last_error`, `last_error_at`, `last_success_at`, `last_latency_ms`, `quota_rpm`, `quota_tpm`, `daily_token_limit`, `monthly_token_limit`, `provider_rpm_limit`, `provider_tpm_limit`, `provider_limit_source`, `proxy_enabled`, `proxy_configured`, `proxy_display`, `api_key_masked` (`••••••••••••`), `created_at`, `updated_at`, plus aggregated `request_count`, `input_tokens`, `output_tokens`, `total_tokens`, `error_count`. The encrypted key, encrypted proxy URL, and any key material never appear.

The request body (`AccountPayload`, used by both create and update; unknown fields are rejected) has: `name` (required), `provider` (default `TokenRouter`), `base_url` (required), `model` (required), `api_key` (required on create; `null`/blank on update keeps the existing key), `proxy_enabled` (default `false`), `proxy_url` (optional write-only proxy URL; required when `proxy_enabled` is `true` on create; `null`/blank on update keeps the stored proxy), `enabled` (default `true`), and optional integers `quota_rpm`, `quota_tpm`, `daily_token_limit`, `monthly_token_limit`, `provider_rpm_limit`, `provider_tpm_limit`, and string `provider_limit_source`. Accepted proxy schemes are `http://`, `https://`, `socks5://`, and `socks5h://`. For updates, send the full payload; an omitted optional limit clears it (same as `null`), and enabling a proxy with no stored or supplied URL returns `400`.

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/accounts` | Session or Bearer | `{accounts: [...]}` ordered active first, then by id, with usage aggregates. |
| `POST` | `/api/accounts` | Mutation | Creates an account (`201`). Every new enabled account joins the active rotation automatically. Ensures a provider state row. |
| `GET` | `/api/accounts/{id}` | Session or Bearer | One public account object (`404` if missing). |
| `PUT` | `/api/accounts/{id}` | Mutation | Updates the account (`AccountPayload`). A blank/`null` `api_key` keeps the existing key, and a blank/omitted `proxy_url` keeps the stored proxy. `proxy_enabled: false` switches the account to a direct connection. Disabling an active account clears `is_active`. |
| `DELETE` | `/api/accounts/{id}` | Mutation | Deletes the account (`{ok: true}`). Request history is preserved with `account_id` set to `NULL` and the `account_name` snapshot intact. Does not delete provider state, cooldowns, or history. |
| `POST` | `/api/accounts/{id}/toggle` | Mutation | Flips `enabled`. Disabling an active account also clears `is_active`. Returns the account. |
| `POST` | `/api/accounts/{id}/activate` | Mutation | Adds this account to the active rotation (other active accounts stay active) and returns it. `409` if disabled. Provider cooldown is never reset. |
| `POST` | `/api/accounts/{id}/deactivate` | Mutation | Clears `is_active` if set and returns the account. |
| `POST` | `/api/accounts/{id}/test` | Mutation | Runs a short real test request (`max_tokens=8`) through this account (even if disabled/inactive; it still respects quotas/cooldown/global limits and uses this account's model). Always HTTP `200` with the summary `{ok, status, latency_ms, model, upstream_model, content, usage, error, error_code, attempts, request_id, account_id, account_name, provider}`; `404` if the account does not exist. Recorded as kind `test`. |

### Settings, dashboard, and monitoring

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/settings` | Session or Bearer | Returns all settings with current values. |
| `PUT` | `/api/settings` | Mutation | Partial patch of known setting keys. Validates ranges; `400` on invalid keys/values. Applies, wakes the health scheduler, returns the full settings object. |
| `GET` | `/api/state?minutes=60` | Session or Bearer | Dashboard snapshot (`minutes` 1–43200, else `400`). See [Metrics and monitoring definitions](#metrics-and-monitoring-definitions). |
| `GET` | `/api/events?minutes=60` | Session or Bearer | Server-Sent Events (`text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`). Sends `retry: 3000`, an immediate `event: metrics` with the dashboard JSON, then repeats every 2 seconds until the client disconnects. Uses the session cookie (EventSource cannot send custom headers). |
| `GET` | `/api/monitoring` | Session or Bearer | Monitoring snapshot: gateway limits, `estimated_limits: null`, providers, accounts, health-check info. |
| `POST` | `/api/monitoring/health-check` | Mutation | Runs one real health check against the next active account in the rotation. Returns `{ran: true, result}` or `{ran: false, result: null, message}` if no active account exists. |
| `POST` | `/api/monitoring/providers/{provider}/clear-cooldown` | Mutation | Clears provider and per-account cooldowns for that provider in memory and in SQLite; returns the gateway status snapshot `{active_requests, queued_requests, cooldowns}`. |

### History

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/history` | Session or Bearer | Query params: `provider`, `model`, `status` (int), `failed` (bool, only failed requests), `kind` (`gateway`, `hermes_test`, `test`, `health`), `start`, `end` (epoch seconds or ISO-8601 with `Z`; invalid → `400`), `limit` (1–500, default 50), `offset` (default 0), `format` (`csv` or `json`). Without `format`: `{items, total, limit, offset, filters}` for completed requests, newest first. Items include `id, timestamp, timestamp_iso, kind, model, upstream_model, provider, account_id, account_identifier ("acct-<id>" or "deleted"), account_name, duration_ms, status, success, input_tokens, output_tokens, total_tokens, attempts, error, error_code, client_disconnected`. With `format`: attachment download of all matching rows (no pagination), `Cache-Control: no-store`. |
| `GET` | `/api/history/facets` | Session or Bearer | Distinct filter values from completed requests: `{providers, models, kinds, statuses}`. |

CSV columns: `timestamp,timestamp_iso,kind,model,upstream_model,provider,account_id,account_name,duration_ms,status,success,input_tokens,output_tokens,total_tokens,attempts,error,error_code`. Neither format includes prompts, completions, or keys.

### Hermes and system service

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/hermes` | Session or Bearer | `{base_url, model: "deepseek-free", gateway_key_masked, upstream_model, provider, active_account, key_file, notes}`. No raw key. |
| `POST` | `/api/hermes/key` | Mutation | The **only** endpoint returning the raw local gateway key: `{gateway_key}` with `Cache-Control: no-store`. |
| `POST` | `/api/hermes/test` | Mutation | Runs a short real completion (`max_tokens=16`, kind `hermes_test`) through the normal active-account/alias path and returns the result summary (same shape as the account test; `ok: false` with an error when no active account exists). |
| `GET` | `/api/system/service` | Session or Bearer | Inspects the unit with `systemctl --user is-enabled` and `is-active` (3-second timeout): `{unit_name: "tokenrouter-command-center.service", installed, active, autostart_enabled, available}`. Never `500` if systemctl is missing. |
| `POST` | `/api/system/autostart` | Mutation | Body `{enabled: bool}`. Runs `systemctl --user enable\|disable tokenrouter-command-center.service` (fixed unit and action, no shell) and returns the same service state. `409` if the unit file is not installed; `500` with a sanitized message if systemctl fails. |

### Example `/api` requests

```bash
# Load the gateway key into a shell variable.
TRCC_KEY="$(cat "$HOME/.local/share/tokenrouter-command-center/gateway.key")"

# Create a private cookie jar and sign in (sets the HttpOnly trcc_session cookie).
COOKIE_JAR="$(mktemp)"
chmod 600 "$COOKIE_JAR"
curl -sS -c "$COOKIE_JAR" -H 'Content-Type: application/json' \
  -d "{\"key\": \"$TRCC_KEY\"}" \
  http://127.0.0.1:4000/api/auth/login

# Read dashboard state with the session cookie.
curl -sS -b "$COOKIE_JAR" 'http://127.0.0.1:4000/api/state?minutes=60'

# Read-only dashboard APIs also accept the gateway key as a Bearer token.
curl -sS -H "Authorization: Bearer $TRCC_KEY" http://127.0.0.1:4000/api/monitoring

# Mutations with a session cookie require X-TRCC-CSRF: 1 and same-origin.
curl -sS -b "$COOKIE_JAR" -X PUT \
  -H 'X-TRCC-CSRF: 1' -H 'Content-Type: application/json' \
  -d '{"gateway_rpm_limit": 30}' \
  http://127.0.0.1:4000/api/settings

# Create an account with a Bearer gateway key (no CSRF header needed for Bearer auth).
curl -sS -X POST \
  -H "Authorization: Bearer $TRCC_KEY" -H 'Content-Type: application/json' \
  -d '{
    "name": "Primary",
    "provider": "TokenRouter",
    "base_url": "https://provider.example.com/v1",
    "model": "deepseek/deepseek-v4.1-flash-1214-free",
    "api_key": "YOUR_UPSTREAM_PROVIDER_KEY"
  }' \
  http://127.0.0.1:4000/api/accounts

# Run a health check and export history as CSV.
curl -sS -X POST -H "Authorization: Bearer $TRCC_KEY" \
  http://127.0.0.1:4000/api/monitoring/health-check
curl -sS -H "Authorization: Bearer $TRCC_KEY" \
  'http://127.0.0.1:4000/api/history?format=csv&failed=true' -o trcc-history.csv

# Remove the temporary cookie jar when done.
rm -f "$COOKIE_JAR"
```

`https://provider.example.com/v1` and `YOUR_UPSTREAM_PROVIDER_KEY` are placeholders; substitute the real base URL and key from your provider. Replace them and never commit real keys to shell history if you can avoid it (for example, read the upstream key from a protected file or enter it in the dashboard instead).

---

## Backup and recovery

### Creating a backup

```bash
~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl backup
```

The command works while the service is running (SQLite online backup API), writes nothing secret to stdout, and:

- Snapshots `data.db` consistently via Python's `sqlite3` backup API into a private temporary directory (cleaned up afterwards, including on failure).
- Copies `master.key`, `gateway.key`, and `launcher.key` (whichever exist) with mode `600`.
- Adds `RESTORE.txt` with step-by-step recovery instructions for this exact path and timestamp.
- Creates `~/.local/share/tokenrouter-command-center/backups/trcc-backup-YYYYmmdd-HHMMSS.tar.gz` atomically with mode `600` (`backups/` is mode `700`).

> **Warning:** the archive contains secrets: `master.key` (which decrypts your stored upstream API keys), `gateway.key` (full access to your local gateway and dashboard APIs), `launcher.key` (dashboard login tickets), and the database with encrypted provider keys and request metadata. Keep it mode `600`, store it encrypted, never upload it to cloud storage or share it. Backups are manual; no automatic schedule or rotation is included.

### Restoring

1. **Stop the service:** `~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl stop`.
2. **Extract the archive into the data directory** (default `~/.local/share/tokenrouter-command-center`, or `$TRCC_HOME` if you use a custom one):
   ```bash
   DATA_DIR="${TRCC_HOME:-$HOME/.local/share/tokenrouter-command-center}"
   mkdir -p "$DATA_DIR" && chmod 700 "$DATA_DIR"
   tar -xzf trcc-backup-YYYYmmdd-HHMMSS.tar.gz -C "$DATA_DIR"
   rm -f "$DATA_DIR/data.db-wal" "$DATA_DIR/data.db-shm"
   chmod 700 "$DATA_DIR"
   chmod 600 "$DATA_DIR/data.db" "$DATA_DIR/master.key" "$DATA_DIR/gateway.key" "$DATA_DIR/launcher.key" 2>/dev/null || true
   ```
   Remove stale `data.db-wal` / `data.db-shm` files from the previous database as shown. Existing key files not present in the archive are left in place; make sure the three key files come from the same backup as `data.db`.
3. **Start and verify:** `scripts/tokenrouter-ctl start`, then `curl -fsS http://127.0.0.1:4000/healthz`. Open the dashboard and confirm accounts, settings, and history.

Alternatively, follow `RESTORE.txt` inside the archive, which contains the same steps with the original paths filled in.

### `master.key` is critical

- `master.key` is the Fernet key that encrypts and decrypts every upstream API key stored in `data.db`. It is not derived from your login or gateway key.
- **`data.db` and `master.key` must be restored together.** A database restored with a different or missing `master.key` cannot decrypt its stored upstream keys: calls fail with `502 key_decryption_failed` (or the app refuses to start if `master.key` is not a valid Fernet key) until matching files are restored.
- **If you lose `master.key`** but still have `data.db`, the stored upstream API keys are unrecoverable. You can start with a fresh `master.key` (removing the old one makes the app create a new one), then edit each account and re-enter its upstream API key; settings, metadata, history, and usage counters in `data.db` remain intact.
- Keep a copy of each backup archive somewhere safe that is separate from the machine, and protect it as strongly as the original keys.

Hermes configuration is not included in this backup because the app never touches it. Back it up separately as described in [Hermes integration](#hermes-integration).

---

## Troubleshooting

### Logs and status

```bash
~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl status
~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl logs            # follow last 200 lines
~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl logs --no-follow 100
journalctl --user -u tokenrouter-command-center.service -f
curl -fsS http://127.0.0.1:4000/healthz
systemctl --user status tokenrouter-command-center.service
```

### The service will not start or never becomes healthy

- Check `journalctl --user -u tokenrouter-command-center.service -n 100 --no-pager` for the traceback.
- Confirm port 4000 is free: `ss -ltnp | grep ':4000'` (another process may be using it). Stop the conflicting process and run `tokenrouter-ctl restart`. For a one-off manual run: `cd ~/Applications/tokenrouter-command-center && .venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 4000 --no-access-log`.
- If the backend starts but `/` returns `503` with "Frontend is not built yet. Run 'npm run build' in frontend.", rebuild the frontend (see below).
- If `systemctl --user` says it cannot connect to the bus, run the command from your normal logged-in desktop session, or check `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`. In containers or bare SSH sessions without a user manager, use the manual Uvicorn command above or re-run `./install.sh` inside a proper login session.
- If `.venv/bin/python` is missing or fails, re-run `./install.sh`; it rebuilds broken virtualenvs.

### Dashboard login or session problems

- **Launcher open fails:** make sure the service is healthy and `$TRCC_HOME/launcher.key` exists and matches the running service's data directory (the unit sets `TRCC_HOME` to the data directory chosen at install time; if you export a different `TRCC_HOME` in your shell, `tokenrouter-ctl open` will look in that directory). Run `tokenrouter-ctl start` once so missing key files can be created on startup.
- **Ticket expired or already used:** launcher tickets are single-use and valid for 120 seconds; just click the launcher again or run `tokenrouter-ctl open` again. Each `open` creates a fresh ticket.
- **Reset dashboard sessions:** clear the `trcc_session` cookie for `127.0.0.1` in your browser, or revoke all sessions server-side:
  ```bash
  scripts/tokenrouter-ctl stop
  DATA_DIR="${TRCC_HOME:-$HOME/.local/share/tokenrouter-command-center}"
  .venv/bin/python - "$DATA_DIR/data.db" <<'PY'
  import sqlite3, sys
  con = sqlite3.connect(sys.argv[1])
  con.execute("DELETE FROM sessions")
  con.execute("DELETE FROM login_tickets")
  con.commit()
  con.close()
  PY
  scripts/tokenrouter-ctl start
  ```
  Run that Python snippet from `~/Applications/tokenrouter-command-center` (or use `sqlite3 "$DATA_DIR/data.db" "DELETE FROM sessions; DELETE FROM login_tickets;"` if you have the CLI). Sessions also expire automatically after 24 hours. Re-open the dashboard with `tokenrouter-ctl open` or sign in again with `gateway.key`.
- **"Invalid host header" / 400 on a hostname:** on this computer, use `http://127.0.0.1:4000` or `http://localhost:4000`. From another device, use the detected LAN IP shown in Settings (for example `http://192.168.1.109:4000`) after LAN access is on. Other hostnames are rejected.
- **LAN device cannot connect:** check that **Allow local network access** is on (it turns off after a service restart), that both devices are on the same network, and that the firewall allows TCP port 4000 (for example, add a UFW rule for 4000/tcp).

### Frontend rebuild

If the UI is stale, blank, or the 503 "Frontend is not built yet" message appears:

```bash
cd ~/Applications/tokenrouter-command-center/frontend
npm ci
npm run typecheck   # optional: tsc --noEmit
npm run build
~/Applications/tokenrouter-command-center/scripts/tokenrouter-ctl restart
```

`npm run build` already runs `tsc --noEmit && vite build`. Re-running `./install.sh` performs the same steps plus dependency refresh.

### Gateway / provider errors

- `no_active_account` (503): no enabled active account exists. Enable and activate one on the Accounts page.
- `model_not_found` (404): use `deepseek-free` or the active account's exact model ID (listed by `/v1/models`).
- `account_quota_exhausted` (429): the account reached its local daily or monthly token hard stop. Wait for the reset time (UTC) or raise/clear the limit in Accounts as appropriate.
- `proxy_unreachable` (502): the account has an enabled proxy, but the gateway could not reach it or the proxy rejected the connection. Check the proxy URL and server in Accounts.
- `proxy_config_error` (502): the account has its proxy enabled, but the stored URL is missing, empty, or cannot be decrypted. Re-enter the proxy URL in Accounts.
- `queue_timeout` (429): the local concurrency/RPM/TPM limits stayed saturated longer than `queue_timeout_seconds`. Wait and retry, or adjust settings deliberately.
- `provider_cooldown` (429/503): the active provider is cooling down after a rate limit or unavailability. Wait for the cooldown, or manually clear the cooldown on Monitoring after confirming with the provider that traffic is safe again. No other account is retried.
- `upstream_auth_failed` (502): the provider rejected the API key (401/403). Edit the account and enter a valid key.
- `key_decryption_failed` (502): `master.key` does not match the key used to encrypt the account's stored key. Restore the matching `master.key` from backup or re-enter the upstream API key.
- `upstream_timeout` / `upstream_unreachable` (504/502): provider connectivity problem. Verify DNS/network and the configured base URL; check Monitoring for recent error details.
- `tor_unreachable` (502): the account uses Tor routing, but nothing is accepting SOCKS connections at the configured local Tor endpoint (`socks5h://127.0.0.1:9050` by default). Start the Tor service or fix `TRCC_TOR_PROXY_URL`. Tor itself is not contacted for an upstream call in this case.
- `tor_route_failed` (502): Tor is running and listening, but no Tor circuit reached the provider after 3 attempts (usually a slow or blocked exit node). Try again shortly; the Tor service and proxy address do not need fixing.
- `invalid_api_key` (401) from `/v1`: the client used the wrong key. Hermes/clients need the local gateway key from `gateway.key`, not an upstream provider key.

### Autostart

- Check `tokenrouter-ctl autostart status` and the Settings page. The unit is enabled/disabled with `systemctl --user`; a fresh install leaves it disabled.
- If enabled but nothing starts after a reboot without logging in, that is normal for user services unless lingering is enabled (`loginctl enable-linger "$USER"`, your choice).
- If the dashboard reports autostart unavailable, the systemd user bus is not reachable from the backend process (for example, the service was launched outside the user manager).

### Installer issues

- Need to skip `pacman` (offline/restricted environment): `TRCC_SKIP_PACMAN=1 ./install.sh`, after installing missing tools yourself.
- `desktop-file-validate` prints `hint:` lines about multiple main categories for `Categories=Development;Network;Utility;`; these are hints, not errors, and validation succeeds.
- If the install directory moved, re-run `install.sh` from the new tree: it rewrites the unit with fresh absolute paths and restarts the service.

---

## Testing and verification

The Python test suite runs against isolated temporary `TRCC_HOME` directories with an injected `httpx.MockTransport`; it does not contact real providers or require API accounts. Frontend checks are static type checking, Oxlint with the `@cloudflare/oxlint-config` preset, Vitest unit tests for formatting and chart helpers, and the production build. A project verification skill at `.cursor/skills/verify-trcc/SKILL.md` describes the build, test, restart, and live checks.

```bash
# Backend test suite (from the project root, using the project virtualenv)
.venv/bin/python -m pytest

# Run a single test file or keyword
.venv/bin/python -m pytest tests/test_gateway_basics.py
.venv/bin/python -m pytest -k "auth"

# Frontend typecheck, unit tests and production build
cd frontend
npm ci
npm run typecheck
npm test
npm run build

# Shell and packaging validation
bash -n install.sh uninstall.sh scripts/tokenrouter-ctl
desktop-file-validate ~/.local/share/applications/tokenrouter-command-center.desktop
systemctl --user status tokenrouter-command-center.service --no-pager
```

The shell scripts can also be checked without installing by rendering the desktop entry template with a temporary path and running `desktop-file-validate` on the result.

### Verification checklist

Use this checklist after installation or upgrades. Record outcomes on the target machine for the release notes; nothing below is claimed as an already-observed result.

| Check | Command / action | Expected |
| --- | --- | --- |
| Backend tests | `.venv/bin/python -m pytest` | All tests pass, no real network calls |
| Frontend unit tests | `cd frontend && npm test` | Vitest suite passes (formatting and chart helpers) |
| Frontend typecheck/lint/build | `cd frontend && npm run typecheck && npm run lint && npm run build` | No type or lint errors; `dist/index.html` produced |
| Shell syntax | `bash -n install.sh uninstall.sh scripts/tokenrouter-ctl` | Exit 0 |
| Installer idempotency | Run `./install.sh` twice | Second run succeeds, data/keys preserved, service healthy |
| Autostart default | `scripts/tokenrouter-ctl autostart status` after fresh install | Off/disabled |
| Health endpoint | `curl -fsS http://127.0.0.1:4000/healthz` | `status: "ok"` JSON |
| Launcher ticket flow | `TRCC_NO_BROWSER=1 scripts/tokenrouter-ctl open` | Prints one-time `/auth?ticket=…` URL; no key echoed |
| Backup and restore | `scripts/tokenrouter-ctl backup`, then restore into a disposable data directory | Archive mode 600; includes `RESTORE.txt`; restored DB passes `PRAGMA integrity_check` |
| Desktop entry | `desktop-file-validate ~/.local/share/applications/tokenrouter-command-center.desktop` | Valid (category hints only) |
| Gateway smoke test | `curl` `/v1/models` and a real completion via Hermes page Test (requires your own configured account) | Model list returns `deepseek-free`; request recorded in History |

### Verification results on the target machine (2026-12-25)

Environment: CachyOS (Arch-based) Linux, Python 3.14.10, Node 26.15.0, npm 12.2.3, Chromium 159 headless.

- **Backend tests:** `.venv/bin/python -m pytest` → 147 passed, 1 skipped (includes `tests/test_load_balancing.py` for multi-account round-robin spreading, hard-stop skipping, health-check rotation, `/v1/models`, and schema migration, plus `tests/test_proxy.py` for proxy defaults, validation, encryption, direct fallback, and real loopback proxy routing; the skipped test in `tests/test_system.py` does not call the real autostart endpoint while a real user unit is installed). Proxy tests use a local loopback proxy, not the internet.
- **Frontend tests:** `npm test` → 2 files, 22 tests passed (Vitest).
- **Frontend typecheck/build:** `tsc --noEmit` exit 0; `npm run build` built `frontend/dist/` successfully.
- **Installer:** `./install.sh` completed all 8 steps, installed the systemd user unit, icons and desktop entry, and started a healthy service at `http://127.0.0.1:4000/healthz`. A re-run preserves existing data and keys.
- **Desktop entry:** `desktop-file-validate` exit 0 (only the expected hint about multiple main categories).
- **Service control:** `tokenrouter-ctl status`, `restart`, `autostart status` (off), `open` with `TRCC_NO_BROWSER=1` (one-time ticket URL, no key printed) and `backup` (mode 600 archive with `RESTORE.txt`) all exited 0. The test backup archive was removed afterwards.
- **Live gateway smoke check:** `/healthz` 200; `/v1/models` 401 without a key and 200 with the gateway key (lists `deepseek-free`); `/v1/chat/completions` with no account returned 503 `no_active_account`; `/api/events` streamed an initial `metrics` event with 2-second updates.
- **Browser check (headless Chromium):** the launcher ticket signed in, all six pages (Dashboard, Accounts, Monitoring, Request History, Hermes, Settings) rendered with no console errors. A temporary dummy account was added through the Accounts dialog: the key never appeared in the page, the card showed the mask and configured limits, a test request against an unreachable local URL produced a clear inline failure, and the account was then deleted through the confirmation dialog. The Hermes key was masked by default, revealed on demand (48 characters), and hidden again. The dummy account and its test request were removed from the database afterwards.
- **Not verified:** a real completion against a real upstream provider, because no provider account or API key was configured on this machine. To check it, add your account in Accounts, activate it, and run the Hermes test or the curl example on the Hermes page.

---

## Uninstall

```bash
cd ~/Applications/tokenrouter-command-center
./uninstall.sh
```

By default, uninstall:

- Stops and disables `tokenrouter-command-center.service`.
- Removes `~/.config/systemd/user/tokenrouter-command-center.service` (and any stale `default.target.wants` enable symlink), reloads the systemd user manager, and resets the failed state.
- Removes the desktop entry, both icon files, the `~/.local/bin/tokenrouter-ctl` link if it points to this app, and refreshes desktop/icon caches.
- **Keeps** the installed application directory and your data directory (`data.db`, `master.key`, `gateway.key`, `launcher.key`, `backups/`).
- Never touches Hermes configuration.

To remove everything, including data and the installed application:

```bash
./uninstall.sh --purge          # interactive: warns and asks you to type "purge" (or "yes")
./uninstall.sh --purge --yes    # non-interactive
```

`--purge` permanently deletes `~/.local/share/tokenrouter-command-center` (default or `$TRCC_HOME`) and `~/Applications/tokenrouter-command-center`. Create a backup first if you may need your data. In non-interactive shells (`stdin` is not a terminal), `--purge` refuses to proceed without `--yes`. Project source directories other than the install target are not deleted. `--help` lists all options.

---

## Project structure

```
tokenrouter-command-center/
├── backend/
│   ├── __init__.py
│   └── app/
│       ├── __init__.py
│       ├── api.py            # /healthz, /api/*, /v1/* routes
│       ├── config.py         # constants, paths (TRCC_HOME), gateway URL
│       ├── database.py       # SQLite schema/WAL/permissions, backup_to
│       ├── deps.py           # dashboard, mutation, gateway auth dependencies
│       ├── gateway.py        # GatewayEngine: queue, limits, retries, cooldown, SSE relay
│       ├── main.py           # app factory, lifespan, middleware, SPA serving
│       ├── metrics.py        # dashboard, monitoring, history, Hermes info
│       ├── security.py       # Fernet CryptoBox, keys, sessions, tickets, redaction
│       ├── settings.py       # validated settings store and defaults
│       └── state.py          # AppState and Pydantic request payloads
├── frontend/
│   ├── index.html
│   ├── package.json / package-lock.json
│   ├── vite.config.ts / tsconfig.json / tailwind.config.js / postcss.config.js
│   ├── components.json
│   └── src/                  # React + TypeScript source (pages, components, lib, styles, lib/__tests__)
├── packaging/
│   ├── tokenrouter-command-center.svg            # original vector icon
│   ├── tokenrouter-command-center-256.png        # rendered 256×256 icon
│   ├── tokenrouter-command-center.desktop.template  # @CTL@ placeholder
│   └── tokenrouter-command-center.service.template  # @APP@/@HOME@/@DATA@ placeholders
├── scripts/
│   └── tokenrouter-ctl       # start/stop/restart/status/open/autostart/backup/logs/help
├── tests/                    # pytest suite with MockTransport, isolated TRCC_HOME
├── docs/
│   └── CONTRACT.md           # authoritative build contract
├── install.sh                # idempotent installer (deps, venv, frontend, unit, launcher)
├── uninstall.sh              # uninstaller (--purge, --yes)
├── requirements.txt          # fastapi, uvicorn, httpx, cryptography, pydantic, socksio
├── requirements-dev.txt      # pytest
├── pytest.ini
└── README.md
```

*(The exact set of frontend source files and optional modules is defined by the tree; see `frontend/src/` and `backend/app/`.)*

---

## Limitations and open items

- **Linux + systemd user services only.** There is no launchd/Windows service integration, packaging, or container image. On non-systemd environments you can run Uvicorn manually, but `tokenrouter-ctl` service commands require `systemctl --user`.
- **Single local user, loopback only.** This is not a multi-tenant server, has no remote access mode, and intentionally cannot bind to external interfaces. The browser cookie is not `Secure` because traffic is HTTP on loopback.
- **Round-robin routing, not failover or quota pooling.** Requests are spread across active enabled accounts. One request never switches accounts on failure, and quotas are never pooled; see [Routing policy and terms compliance](#routing-policy-and-terms-compliance).
- **Fixed local endpoint.** `install.sh`, `tokenrouter-ctl`, the desktop actions, and the service template assume `127.0.0.1:4000`. Changing the port requires editing the unit and the scripts consistently.
- **Manual backups.** No scheduled backups, rotation, or archive encryption are built in; archives are mode 600 and contain secrets. Keep off-machine copies separately protected.
- **Metrics are limited to what is observable locally.** No provider account-balance lookup, no GPU/CPU/server-load tracking, no estimated limits, and no prompt/completion storage. Uptime is a heartbeat-based estimate of local process liveness.
- **Health checks and tests consume real provider quota** whenever enabled or triggered; the default health-check interval is `0` (off).
- **Hermes is never configured automatically.** Provider option names and config file locations vary by Hermes version; follow Hermes' documentation and back up its configuration before manual edits.
- **Frontend must be built.** The FastAPI server serves static files from `frontend/dist/`; a missing build returns a clear 503 message until `npm run build` (or `./install.sh`) is run. No CDN assets are used.
- **Autostart starts at user login.** Starting at boot without login requires opting into `loginctl enable-linger` yourself.
- **Uninstall defaults to keeping data.** `--purge` is irreversible and prompts unless `--yes` is supplied.
- **Real upstream call not exercised during installation checks.** Backend and UI flows were verified with a mocked upstream transport and a local dummy account, because no provider credentials were entered. The first real completion happens after you add and activate your own account. Any future browser E2E suite should use a disposable `TRCC_HOME` and mocked upstream transport, never real provider accounts.
