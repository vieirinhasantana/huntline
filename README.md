<p align="center">
  <img src="assets/logo.jpg" alt="Huntline logo" width="240" />
</p>

# Huntline

[![Website](https://img.shields.io/badge/website-huntline.dev-111111.svg)](https://huntline.dev)
[![CI](https://github.com/vieirinhasantana/huntline/actions/workflows/ci.yml/badge.svg)](https://github.com/vieirinhasantana/huntline/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-111111.svg)](https://www.python.org/downloads/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-111111.svg)](LICENSE)

**Opportunity discovery for AI agents.** Huntline is an open-source MCP + A2A server that collects opportunities from pluggable sources, filters and scores them deterministically, and re-verifies them live.

Website: https://huntline.dev · API: `https://api.huntline.dev` · Built on [`agent-suite-oss`](https://agent-suite.dev).

## Features

- **Pluggable connectors**: `StaticListConnector`, `RSSFeedConnector` (DTD/XXE blocked) and `A2ARegistryConnector` (public Agent Cards).
- **Deterministic pipeline**: canonical-hash deduplication, hard filters (region, language, stack, value, deadline) and a `fit_score` from 0 to 100 — no LLM in the ranking.
- **Watches**: continuous radar that notifies a callback URL via A2A webhook, once per match.
- **Live verification**: `huntline_verify_target` re-checks URL liveness and deadlines, with SSRF protection against private/loopback addresses.
- **Optional x402 paywall** on `POST /a2a/tasks`.
- **Dual protocol**: MCP (stdio / Streamable HTTP at `/mcp`) and A2A (`/.well-known/agent-card.json`, `/a2a/tasks`).
- **SQLite by default, PostgreSQL by configuration** — no code changes.

## Quick start

```bash
git clone https://github.com/vieirinhasantana/huntline.git
cd huntline
cp .env.example .env
uv sync
uv run python -m huntline          # HTTP on http://127.0.0.1:8002
uv run python -m huntline --transport stdio   # MCP over stdio
```

Index sources and search:

```bash
curl -X POST http://127.0.0.1:8002/oss/sync
```

## Interfaces

| Protocol | Surface |
| :--- | :--- |
| MCP tools | `huntline_search`, `huntline_create_watch`, `huntline_list_watches`, `huntline_update_watch_status`, `huntline_verify_target` |
| A2A skills | `huntline-search`, `huntline-create-watch`, `huntline-verify-target` |
| REST & Ops | `POST /oss/sync`, `GET /oss/opportunities`, `GET /oss/watches`, `PATCH /oss/watches/{watch_id}`, `POST /oss/watches/run`, `POST/GET /oss/revocations`, `GET /.well-known/oauth-protected-resource`, `GET /health`, `GET /ready`, `GET /metrics` |

Domains: `b2b_leads`, `jobs`, `tenders`, `a2a_agents`, `custom`.

## Configuration

Copy `.env.example` to `.env`. OS environment variables override `.env`.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AGENT_SUITE_AGENT_ID` / `AGENT_SUITE_ORG_ID` | `huntline-agent-01` / `local-org` | Default identity for watches |
| `HUNTLINE_HOST` / `HUNTLINE_PORT` | `127.0.0.1` / `8002` | HTTP bind address |
| `HUNTLINE_BASE_URL` | derived | Public URL advertised in the Agent Card (`https://api.huntline.dev` in prod) |
| `HUNTLINE_DB_PATH` | `./huntline.db` | SQLite file |
| `DATABASE_URL` / `HUNTLINE_DATABASE_URL` | – | PostgreSQL DSN (takes precedence over SQLite) |
| `HUNTLINE_DEFAULT_LIMIT` | `10` | Default result limit (1–50) |
| `HUNTLINE_RSS_FEEDS`, `HUNTLINE_JSON_FEEDS` | – | Comma-separated RSS/JSON feed URLs |
| `HUNTLINE_GITHUB_REPOS`, `HUNTLINE_GITHUB_TOKEN` | – | Comma-separated `owner/repo` issue feeds + optional GitHub token |
| `HUNTLINE_A2A_CARDS`, `HUNTLINE_TRUST_PUBLIC_KEY_PATH` | – | Comma-separated Agent Card URLs + PEM key to verify trust badges |
| `HUNTLINE_WATCH_POLL_SECONDS` | `0` | Background watch sync/dispatch interval (`0` disables scheduler) |
| `X402_PAY_TO`, `X402_SEARCH_PRICE_MICROS` | – / `0` | Enable x402 payment on `/a2a/tasks` when both set |
| `X402_NETWORK`, `X402_ASSET`, `X402_FACILITATOR_URL` | `base-sepolia` / `USDC` / – | x402 settings and remote facilitator endpoint |
| `HUNTLINE_REQUIRE_AUTH`, `HUNTLINE_AUTH_API_KEYS` | `false` / – | Require Bearer JWT or `X-API-Key` on `/mcp`, `/a2a/*`, `/oss/*` |
| `HUNTLINE_AUTH_JWT_PUBLIC_KEY_PATH`, `HUNTLINE_AUTH_JWT_ISSUER`, `HUNTLINE_AUTH_JWT_AUDIENCE` | – | ML-DSA-65 JWT verification + OAuth resource metadata |
| `HUNTLINE_CORS_ORIGINS`, `HUNTLINE_RATE_LIMIT_RPM`, `HUNTLINE_MAX_BODY_BYTES` | – / – / `1048576` | Edge CORS, per-client rate limiting, and body cap |
| `HUNTLINE_WEBHOOK_HMAC_SECRET`, `HUNTLINE_WORKERS`, `AGENT_SUITE_LOG_JSON` | – / `1` / `false` | Signed A2A/watch webhooks, multi-worker Uvicorn, JSON logs |

## PostgreSQL

```bash
uv sync --extra postgres
export DATABASE_URL="postgresql://huntline:huntline@localhost:5432/huntline"
uv run python -m huntline
```

## Docker & Production Deployment

Slim multi-stage image (`python:3.12-slim`), non-root user, data in `/data`:

```bash
docker compose up --build                       # SQLite (dev/local)
POSTGRES_PASSWORD=secret HUNTLINE_AUTH_API_KEYS=hl-prod-key \
  docker compose -f docker-compose.prod.yml up -d --build  # Production (PostgreSQL + auth + workers)
```

Production guardrails (`HUNTLINE_ENV=production`) fail closed unless PostgreSQL `DATABASE_URL` and authentication (`HUNTLINE_REQUIRE_AUTH=true` + API keys or JWT public key) are configured. Multi-worker watch polling uses PostgreSQL advisory locks (`scheduler_lease`) so only one worker polls each cycle. Configure Kubernetes/load-balancer probes against `/health`, `/ready`, and `/metrics`.

## Architecture

Clean Architecture: `interfaces → application / infrastructure → domain`. See [ARCHITECTURE.md](ARCHITECTURE.md) and [AGENTS.md](AGENTS.md).

## Development

```bash
uv run ruff check src tests
uv run mypy
uv run pytest -v
```

## License

[Apache 2.0](LICENSE)
