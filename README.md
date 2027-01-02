<p align="center">
  <img src="packaging/tokenrouter-command-center.svg" width="88" height="88" alt="TokenRouter Command Center icon" />
</p>

<h1 align="center">TokenRouter Command Center</h1>

<p align="center">
  A local-first AI routing gateway and observability console for your OpenAI-compatible accounts.
</p>

<p align="center">
  <a href="VERSION"><img alt="Version" src="https://img.shields.io/badge/version-1.2.0-ec4899" /></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux-0a0c12" />
  <img alt="License" src="https://img.shields.io/badge/license-MIT-0a0c12" />
</p>

TokenRouter Command Center runs on your computer, binds to `127.0.0.1:4000`, and puts one OpenAI-compatible endpoint in front of all your upstream accounts. Active accounts share traffic in round-robin order. The dashboard shows live requests, tokens, latency, provider health, limits, and request history. No external server, no telemetry, and no cloud account are needed.

> Version **1.2.0** · Version source: [`VERSION`](VERSION) · Release notes: [`CHANGELOG.md`](CHANGELOG.md)

---

## Features

- **One local OpenAI-compatible endpoint.** Use `/v1/models` and `/v1/chat/completions` with any OpenAI-compatible client, Hermes, or the bundled helpers.
- **Multi-account round-robin routing.** Add many upstream provider accounts. Enabled active accounts take turns in order. One request never switches account in the middle.
- **Bad accounts recover automatically.** Accounts with a recorded error or rate limit are skipped during their cooldown, then retried when the cooldown ends.
- **Automatic rate-limit recovery.** On HTTP 429, the request waits for the provider cooldown and retries in place inside the same request. No user action is needed. 503 responses use exponential backoff. Cooldowns are per account when a provider has several active accounts.
- **Admission control and hard stops.** Set RPM, TPM, concurrency, queue timeout, per-account RPM/TPM, and daily/monthly token stops. Over-limit accounts are skipped.
- **Live dashboard.** Requests, success rate, tokens, latency, request charts, provider status, and cooldowns refresh over Server-Sent Events every 2 seconds.
- **Monitoring from real data.** Provider health, observed traffic, HTTP status history, recent errors, and rate-limit headers returned by providers. Limits are never guessed.
- **Request history and export.** Metadata-only history with filters, pagination, and CSV/JSON export. Prompts and completions are never stored.
- **Proxy support.** Direct, manual proxy, automatic proxy pool with health checks and cooldown, and Tor routing (`socks5h`).
- **Local AI gateway.** A separate `/local/v1` gateway for Ollama models, with model scanning, context and token limits, effort levels, and service controls. The app can also add local models as regular accounts.
- **Hermes integration page.** Shows the base URL, active model, masked gateway key, a reveal button, and a test request.
- **Desktop app and tray.** Native GTK window, tray menu with gateway state, close to tray, and desktop notifications for gateway stops, provider cooldown, and hard stops.
- **CLI and backups.** `tokenrouter-ctl` controls the systemd user service, opens the dashboard with a one-time login ticket, manages autostart, and creates consistent SQLite backups.
- **Automatic git updates.** Auto update is on by default. The app checks the remote every 6 hours and installs a new commit when the checkout is clean. A "What's new" changelog shows once after an update.
- **Private by default.** Loopback-only binding, session cookie and CSRF protection, encrypted upstream keys, write-only key fields, LAN access off by default.

---

## Requirements

- Linux with a systemd user session (installer supports Arch-based systems with `pacman`; other distributions work when the tools below exist).
- Python 3.10+ with `venv` and SQLite support.
- Node.js 18+ and npm to build the dashboard. The AppImage ships a prebuilt dashboard.
- `curl` and `tar`.
- Optional: GTK 3 + WebKit2GTK 4.1 + PyGObject for the native window, `rsvg-convert` for icon rendering, and desktop tools for icon and launcher cache refresh.
- `uv` is used when present; otherwise the installer uses `python3 -m venv` and `pip`.

---

## Installation

### Option 1: Source installer

```bash
git clone https://github.com/sherlock00717/tokenrouter-command-center.git
cd tokenrouter-command-center
chmod +x install.sh uninstall.sh scripts/tokenrouter-ctl
./install.sh
```

The installer is safe to run again. It:

1. Checks dependencies and installs missing packages on Arch-based systems. Set `TRCC_SKIP_PACMAN=1` to skip this step.
2. Copies the app to `~/Applications/tokenrouter-command-center` when run from another folder.
3. Builds the Python virtualenv in `.venv` and installs requirements.
4. Runs `npm ci` and `npm run build` for the dashboard.
5. Creates the private data directory `~/.local/share/tokenrouter-command-center` and verifies permissions.
6. Installs and starts the systemd user unit `tokenrouter-command-center.service` on `0.0.0.0:4000` (loopback requests only until LAN access is on). Autostart is not enabled by default.
7. Installs the SVG and PNG icons and the application menu entry.
8. Waits for `http://127.0.0.1:4000/healthz` and prints a summary.

### Option 2: AppImage

Run the AppImage file. On first run it installs the app under `~/Applications`, installs dependencies with the bundled `uv`, creates the desktop launcher and systemd unit, starts the app, and opens it. If Ollama is missing, setup can also install a user-local Ollama runtime and a small local model.

Build an AppImage and source archives with:

```bash
packaging/build-appimage.sh
```

Output goes to `~/Documents/TokenRouter-Command-Center/`, together with `SHA256SUMS`.

### What gets installed where

| Path | Contents |
| --- | --- |
| `~/Applications/tokenrouter-command-center/` | Application files |
| `~/.local/share/tokenrouter-command-center/` | `data.db`, encrypted keys, backups, logs. Mode `700`. |
| `~/.local/share/tokenrouter-command-center/gateway.key` | Gateway API key and console login key. Mode `600`. |
| `~/.config/systemd/user/tokenrouter-command-center.service` | systemd user service |
| `~/.local/share/applications/tokenrouter-command-center.desktop` | Desktop launcher |
| `~/.local/share/icons/hicolor/` | App icons |
| `~/.local/bin/tokenrouter-ctl` | CLI shortcut when the path is free |

---

## First run

1. Open the dashboard:
   - From the application menu, or
   - `~/.local/bin/tokenrouter-ctl open`, or
   - `http://127.0.0.1:4000` in a browser.
2. Sign in with your **gateway key**. Read it with:

   ```bash
   cat ~/.local/share/tokenrouter-command-center/gateway.key
   ```

   Opening from the application menu or `tokenrouter-ctl open` signs you in with a one-time ticket.
3. Open **Accounts** and click **Add account**. Enter a name, provider label, base URL, model ID, and API key. The key is encrypted before it is saved and is never shown again.
4. The new enabled account joins the active rotation. You can also deactivate, test, edit, or delete accounts, and set per-account quotas and hard stops.
5. Copy the gateway endpoint and key into your client:

   ```bash
   export TRCC_KEY="$(cat ~/.local/share/tokenrouter-command-center/gateway.key)"

   curl http://127.0.0.1:4000/v1/models \
     -H "Authorization: Bearer $TRCC_KEY"

   curl http://127.0.0.1:4000/v1/chat/completions \
     -H "Authorization: Bearer $TRCC_KEY" \
     -H "Content-Type: application/json" \
     -d '{
       "model": "your-model-id",
       "messages": [{"role": "user", "content": "Hello"}]
     }'
   ```

The model ID must match the model configured on an active account. `GET /v1/models` lists active model IDs.

---

## Using the dashboard

| Page | What it does |
| --- | --- |
| **Dashboard** | Live requests, success rate, tokens, latency, charts, active rotation, queue, and limits. |
| **Accounts** | Upstream accounts, API keys, proxies, quotas, hard stops, activation, and tests. |
| **Proxy Pool** | Import proxies, test them, view cooldowns, and choose automatic/Tor routing per account. |
| **Monitoring** | Provider health, cooldowns, observed limits, provider headers, status history, and recent errors. |
| **Local AI** | Local Ollama models, separate `/local/v1` gateway, effort and token settings, service controls. |
| **Request History** | Completed request log with filters, pagination, CSV/JSON export. |
| **Hermes** | Connection details, masked key, reveal/copy key, and a test request. |
| **Device** | CPU, GPU, memory, temperature, fans, and host stats. |
| **Settings** | Limits, timeouts, retries, cooldowns, health checks, LAN access, gateway key, service, and software updates. |

### Gateway limits and retries

- Request limits: `gateway_rpm_limit`, `gateway_tpm_limit`, `gateway_concurrency`, `queue_timeout_seconds`.
- Per-account limits: `quota_rpm`, `quota_tpm`, daily and monthly token stops. Stops reset at 00:00 UTC (day) or the next UTC month.
- HTTP 429 and 503 retry on the same account up to `max_retries` times.
- HTTP 429 waits for `provider_cooldown_seconds` (or the provider `Retry-After` if larger) and retries inside the same request, as long as the wait fits inside `request_timeout_seconds`.
- HTTP 503 uses exponential backoff from `retry_base_delay_seconds` up to `retry_max_delay_seconds`.
- Other errors (400, 401, 403, 500, timeouts, network failures) return at once without retrying.
- While an account is cooling down, new requests skip it. When a provider has one active account, new requests fail fast with a clear cooldown error and `Retry-After`.

---

## Hermes and OpenAI-compatible clients

- Base URL: `http://127.0.0.1:4000/v1`
- API key: your gateway key
- Model: an active model ID from `/v1/models`
- Requests require `Authorization: Bearer <gateway key>`. Upstream provider keys are never accepted by the gateway.

The Hermes page shows these values and can run a real short test request. The app never edits Hermes configuration.

---

## CLI: `tokenrouter-ctl`

Run `~/.local/bin/tokenrouter-ctl help` for the full list.

| Command | Action |
| --- | --- |
| `open` | Start the service if needed and open the dashboard with a one-time login link |
| `app` | Open the native desktop window |
| `start` / `stop` / `restart` | Control `tokenrouter-command-center.service` |
| `status` | Show service state, health, URL, and data directory |
| `autostart on` / `off` / `status` | Control login autostart |
| `backup` | Create a consistent backup archive in `~/.local/share/tokenrouter-command-center/backups/` |
| `logs` | Follow the service log with `journalctl --user` |

Environment variables: `TRCC_HOME` (data directory), `TRCC_NO_BROWSER=1` (print the login URL only), `TRCC_HEALTH_TIMEOUT` (wait for health, default 20 seconds).

---

## Updates and versioning

- The version comes from the root [`VERSION`](VERSION) file. The backend, dashboard, and packaging all read this one file.
- Release notes live in [`CHANGELOG.md`](CHANGELOG.md). The project uses semantic versioning: MAJOR for breaking changes, MINOR for new features, PATCH for fixes.
- **Auto update is on by default.** The app checks the git remote every 6 hours and applies a new commit when the checkout is clean and fast-forwardable.
- Manual controls are in **Settings → Software update from git**: **Check for updates**, **Update now**, and the auto update switch.
- After an update, the next console open shows a **"What's new"** changelog dialog once. Closing it marks it as seen.
- Auto update needs a clean git checkout with no local commits ahead of the remote.
- Optional environment variables: `TRCC_UPDATE_CHECK_INTERVAL_SECONDS` (default 21600, minimum 30), `TRCC_UPDATE_APP_DIR`, `TRCC_UPDATE_NO_RESTART=1`.

---

## Security and privacy

- The service listens on `0.0.0.0:4000` so LAN access can be turned on without a restart, but only loopback clients are allowed until you turn on **LAN access** in Settings. LAN access resets to off after every restart.
- The console uses an HttpOnly, SameSite=Strict session cookie. Mutating API calls require a CSRF header. Logging out clears the session.
- Upstream API keys and proxy URLs are encrypted at rest with Fernet (`master.key`) and are write-only in the API and UI.
- The gateway key and launcher key are stored with mode `600` in a mode `700` data directory. Keep them private.
- No telemetry, no analytics, no external CDNs or web fonts. The dashboard is served from local static files.
- Request history stores metadata only: model, account, status, latency, tokens, and error text. Prompts and completions are never stored.
- No API keys or credentials are committed to this repository. Tests use clearly fake placeholder keys.

### Backup and restore

```bash
~/.local/bin/tokenrouter-ctl backup
```

Backups contain `data.db`, `master.key`, `gateway.key`, and `launcher.key` in a mode-600 archive. Restore by stopping the service, extracting the archive into the data directory, and starting the service again. Keep `master.key` safe: without it, encrypted account keys cannot be decrypted.

---

## Development

```bash
# Backend tests (uses a temporary data directory and mock upstream)
.venv/bin/python -m pytest -q

# Frontend typecheck and production build
cd frontend
npm run build

# Frontend unit tests
npm test
```

Project layout:

```text
backend/app/      FastAPI app, gateway engine, updater, monitoring, local LLM, device APIs
frontend/         React + TypeScript + Tailwind dashboard
desktop/          GTK window, tray icon, and notifications
scripts/          tokenrouter-ctl CLI
packaging/        AppImage build, icons, systemd unit and desktop templates
tests/            Backend integration tests
docs/CONTRACT.md  Detailed build contract and behavior reference
CHANGELOG.md      Release notes
VERSION           Single version source
```

Detailed behavior and API contracts are in [`docs/CONTRACT.md`](docs/CONTRACT.md).

---

## Troubleshooting

```bash
~/.local/bin/tokenrouter-ctl status
~/.local/bin/tokenrouter-ctl logs
systemctl --user status tokenrouter-command-center.service
curl http://127.0.0.1:4000/healthz
```

- **Service does not start:** check the logs and confirm the virtualenv and `frontend/dist/index.html` exist. Re-run `./install.sh` to repair.
- **Login fails:** read the key again from `~/.local/share/tokenrouter-command-center/gateway.key`. If you changed the key, use the new one.
- **No active account / HTTP 503:** add an account in Accounts and make sure it is enabled and active.
- **Rate limit or cooldown:** wait for the cooldown time. The dashboard shows the remaining time. You can clear a cooldown from Monitoring.
- **Port 4000 is in use:** stop the other process or change the port in the service unit and `TRCC_GATEWAY_URL`.
- **Auto update says it cannot update:** commit or stash local changes, or remove local commits that are ahead of the remote.

---

## Uninstall

```bash
./uninstall.sh
```

The uninstaller stops and removes the systemd unit, launcher, and icons. Your data directory is kept unless you remove it by hand.

---

## License

MIT. See [`LICENSE`](LICENSE).
