# Changelog

All notable changes to TokenRouter Command Center are listed here. The app
version comes from the `VERSION` file at the repository root. Use semantic
versioning: MAJOR for breaking changes, MINOR for new features, PATCH for fixes.

## [1.2.1] — 2027-01-02 — Live account flow graph

- Dashboard: restored the live account flow graph (LiveFlowGraph) on the dashboard.

## [1.2.0] — 2027-01-02 — Account recovery and stable Tor circuits

- Added a self-contained mock app under `yrslft` that renders active, idle, and error graph states.
- Added GIF files and PNG screenshots for the active, idle, and error states in `yrslft`.
- Updated the dashboard page to reference the new highlight assets.
- Added this change log entry.
- Dashboard: added buttons to retry errored accounts (clear cooldowns) and to switch errored or rate-limited accounts to the Tor proxy.
- Tor: reuse the same circuit within a 2-hour window instead of rotating a new SOCKS username per request; failed circuits are retried on the same circuit.

## [1.1.0] — 2027-01-01 — OmniRoute-inspired console

- New dark console style: grid background, pink accent, and a compact sidebar.
- New sign-in screen with product highlights.
- A "What's new" changelog dialog shows once after an update.
- Automatic git updates are on by default.
- Rate-limited requests wait for the provider cooldown and retry inside the same request.
- One `VERSION` file now drives the backend, dashboard, and packaging version.

## [1.0.0] — 2025-12-25

- First release.
