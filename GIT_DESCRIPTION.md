# TokenRouter Command Center — Git repository description

**Repository name:** `tokenrouter-command-center`

**Short description (GitHub "About"):**

> Local-first OpenAI-compatible AI gateway and control center. Routes requests across accounts, runs local Ollama models, manages a proxy pool, and shows live usage. Runs on your machine.

**Topics:**

`ai-gateway` `openai-compatible` `ollama` `local-ai` `load-balancing` `proxy-pool` `fastapi` `react` `typescript` `linux` `mit-license`

**README intro:**

TokenRouter Command Center is a local-first control plane, OpenAI-compatible routing gateway, and observability dashboard for TokenRouter-style upstream accounts. Enabled active accounts share traffic in round-robin order. It runs entirely on your machine, listens on port `4000`, stores everything in a private local data directory, and never phones home. Other devices on the local network are blocked unless you turn on LAN access in Settings; LAN access turns off after every service restart.

**Details:**

- Version: 1.0.0
- Platform: Linux with a systemd user session
- License: MIT
- Stack: Python (FastAPI) backend, React + TypeScript dashboard
- Local AI: Ollama setup is automatic, with no manual provider, API key, or model setup
- Packaging: AppImage plus source archive (`.tar.gz` and `.zip`)
