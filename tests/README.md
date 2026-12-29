# Backend test suite

Scope: backend integration tests for TokenRouter Command Center. They use
`fastapi.testclient.TestClient` against `create_app(home, upstream_transport=...)`
with an injected in-memory mock upstream (`MockUpstream` in `conftest.py`).
No real network calls, no real user data directory, and no real systemd
changes are made. The separate Playwright/e2e suite and live SSE endpoint checks
are out of scope here.

Run from the project root:

```bash
.venv/bin/python -m pytest
# or a single module
.venv/bin/python -m pytest tests/test_auth.py -q
```

## Layout

- `conftest.py` — `TRCC_HOME` bootstrap (before importing `backend.app.main`),
  `MockUpstream` transport + response builders (`ok_chat_response`,
  `error_response`, `sse_response`, `SequenceHandler`), `TestEnv` wrapper,
  fixtures `env` (isolated app, small fast settings) and `env_factory`
  (custom settings/handlers or shared home for restart tests), DB seeding
  helpers (`insert_request`, `insert_attempt`) and assertion helpers
  (`assert_openai_error`, `assert_retry_after`).
- `test_auth.py` — `/healthz`, 401 enforcement, OpenAI error envelope,
  login/cookie attributes, cookie auth + CSRF, logout/revocation, launcher
  tickets (single-use, invalid, expired).
- `test_accounts.py` — accounts CRUD, encryption at rest, key masking,
  no plaintext keys in SQLite/WAL/API responses, 0600/0700 permissions,
  edit semantics, 10-account scale, activation/toggle rules, history survives
  deletion.
- `test_validation.py` — base_url validation (http remote / credentials / https
  / loopback), API key requirements, settings validation and defaults.
- `test_gateway_basics.py` — `/v1/models`, alias routing, upstream auth,
  body forwarding, request/attempt/account/provider recording, model/body
  errors, no-active-account behavior.
- `test_streaming.py` — SSE relay, `stream_options.include_usage`, usage
  recording, incomplete stream (EOF without `[DONE]`) recorded as 502.
- `test_retries_cooldown.py` — 429/503 retries and backoff, Retry-After
  handling, exhausted cooldowns, local cooldown blocking, no auto account
  switching, per-provider cooldown, 500/401/403/400 mappings and sanitization.
- `test_quotas_queue.py` — daily/monthly token hard stops, account RPM queue
  timeout, gateway TPM gate, concurrency serialization and queue timeout.
- `test_timeout_network.py` — upstream read timeout -> 504, network error ->
  502, no retries, attempts recorded with status 0.
- `test_tools_health_hermes.py` — account test endpoint (including disabled
  accounts), Hermes info/key/test endpoints, manual health check, stats
  counting for all request kinds.
- `test_metrics.py` — dashboard state shape, all stats fields/success rate,
  rolling 60s RPM/TPM, series bucket counts/zero-fill/scaling, uptime from
  heartbeats.
- `test_monitoring.py` — configured/published/observed limits, no estimated
  limits, observed rolling maxima, status counts/history, recent errors,
  cooldown visibility, provider-reported headers, clear-cooldown, hard-stop
  flags.
- `test_history.py` — filters (provider/model/status/failed/kind/time epoch+ISO
  /combined), pagination, facets, JSON/CSV exports, and verification that
  prompts/completions/keys never hit SQLite, exports, or logs.
- `test_persistence.py` — restart with same home preserves keys, accounts,
  active state, settings, history and stats, and stored keys remain usable.
- `test_system.py` — system service status shape and autostart 409 when the
  unit is absent (uses a fake HOME; refuses to touch a real unit).

## Notes

- The `env` fixture applies small timings via `PUT /api/settings`
  (`retry_base_delay_seconds=0.01`, `retry_max_delay_seconds=0.05`,
  `retry_after_max_wait_seconds=0.2`, `queue_timeout_seconds=0.5`,
  `provider_cooldown_seconds=1.0`, etc.) so tests stay fast and deterministic.
- `MockUpstream` handlers receive a `RecordedRequest` (URL, lowercased headers,
  parsed JSON body, raw bytes, timestamp, 1-based call number, httpx timeout
  extension) and may be sync or async. It tracks every request and the peak
  number of in-flight calls. Async handlers are bounded by the request's read
  timeout extension (raising `httpx.ReadTimeout`), since custom httpx
  transports are responsible for timeout enforcement. Raise/return an `httpx`
  exception instance to simulate other transport errors.
- Client-disconnect (499) is not tested because Starlette's in-process
  `TestClient` always consumes the response stream to completion; the live
  `/api/events` SSE stream is likewise left to manual/live verification.
