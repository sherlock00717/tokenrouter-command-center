---
name: verify-trcc
description: Launch and verify TokenRouter Command Center through its real dashboard, HTTP API, and desktop app.
---

# Verify TokenRouter Command Center

Use this skill to prove a change works in the real app. The repo lives at
`~/Applications/tokenrouter-command-center`. The live service is the user's
real app: shared state, port 4000, and local data. Do not start a second live
instance on port 4000. Use pytest for isolated backend instances.

## Surface

- Desktop window (`desktop/trcc_app.py`, GTK/WebKit) with tray icon and local
  error page.
- Dashboard SPA at `http://127.0.0.1:4000/` (React build in `frontend/dist`,
  served by FastAPI). Login: POST `/api/auth/login` with the gateway key, or
  use the one-time launcher ticket from `scripts/tokenrouter-ctl open`.
- OpenAI-compatible gateway at `http://127.0.0.1:4000/v1` (Bearer gateway key).
- CLI: `scripts/tokenrouter-ctl` (service control, open, backup, logs).

## Run and isolate

- Live service: `scripts/tokenrouter-ctl status` then
  `scripts/tokenrouter-ctl restart` only after a backend change.
  `restart` waits for health.
- Build frontend after UI changes:
  `cd frontend && npm run typecheck && npm run lint && npm run build`.
- Backend tests use temporary data dirs. Run focused tests:
  `.venv/bin/python -m pytest -q -p no:warnings tests/<file>.py`.
- Do not run two live services on port 4000. Do not print key values.

## Drive

Authenticated API check (temp cookie jar, never echo the key):

```bash
cd ~/Applications/tokenrouter-command-center
jar=$(mktemp)
key=$(cat ~/.local/share/tokenrouter-command-center/gateway.key)
curl -fsS -c "$jar" -H "Content-Type: application/json" \
  -d "{\"key\":\"$key\"}" http://127.0.0.1:4000/api/auth/login >/dev/null
curl -fsS -b "$jar" http://127.0.0.1:4000/api/network/access
curl -fsS -b "$jar" http://127.0.0.1:4000/api/host/stats
# Mutations also need: -H "X-TRCC-CSRF: 1"
rm -f "$jar"
```

Public health: `curl -fsS http://127.0.0.1:4000/healthz`.

LAN gate check while LAN access is off (expect HTTP 403; substitute the host's
LAN IP from `/api/network/access`):
`curl -s -o /dev/null -w "%{http_code}\n" http://192.168.1.109:4000/healthz`.

Browser/desktop check: use the browser or computer tools on the dashboard
pages (Settings, Device, Local AI) or the desktop window. Take screenshots as
evidence. Record exact URL, action, and visible result.

## Observe

Capture: command exit codes, pytest summary, HTTP status and response fields,
rendered pages or screenshots, service status/logs (`scripts/tokenrouter-ctl
status`, `journalctl --user -u tokenrouter-command-center -n 50`). Never
capture secrets, prompts, or completions.

## Tor routing checks

Accounts can use `proxy_mode="tor"` (local Tor SOCKS at `socks5h://127.0.0.1:9050`,
override `TRCC_TOR_PROXY_URL`). Check it without touching accounts:

```bash
curl -fsS -H "Authorization: Bearer $(cat ~/.local/share/tokenrouter-command-center/gateway.key)" \
  http://127.0.0.1:4000/api/proxies | python3 -c "import sys,json;print(json.load(sys.stdin)['tor'])"
curl -fsS -X POST -H "Authorization: Bearer $(cat ~/.local/share/tokenrouter-command-center/gateway.key)" \
  http://127.0.0.1:4000/api/accounts/<tor-account-id>/test
```

`tor_unreachable` means nothing listens on the SOCKS port (start `tor.service`);
`tor_route_failed` means Tor is up but circuits failed after retries (slow exit).
A single Tor request can take ~2-7s, so do not treat that as a hang.

## Cleanup and risky actions

- Delete temporary cookie jars and screenshots.
- If you enable LAN access during a check, turn it off again from loopback.
  LAN access turns off automatically after every service restart.
- Do not change accounts, keys, settings, or backups unless the task requires
  it. Do not leave test accounts behind.
- The desktop app can show an error page when the gateway is down; fix the
  cause (e.g. start the service), do not hide the error page.
