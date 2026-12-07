<p align="center">
  <img src="assets/logo.jpg" alt="Huntline logo" width="240" />
</p>

# Huntline

[![CI](https://github.com/vieirinhasantana/huntline/actions/workflows/ci.yml/badge.svg)](https://github.com/vieirinhasantana/huntline/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-111111.svg)](https://www.python.org/downloads/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-111111.svg)](LICENSE)

**Opportunity discovery for AI agents.** Huntline is an open-source MCP + A2A server that collects opportunities from pluggable sources, filters and scores them deterministically, and re-verifies them live.

Built on [`agent-suite-oss`](https://pypi.org/project/agent-suite-oss/).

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
| MCP tools | `huntline_search`, `huntline_create_watch`, `huntline_verify_target` |
| A2A skills | `huntline-search`, `huntline-create-watch`, `huntline-verify-target` |
| REST | `POST /oss/sync`, `POST /oss/watches/run`, `GET /health` |

Domains: `b2b_leads`, `jobs`, `tenders`, `a2a_agents`, `custom`.

## Configuration

Copy `.env.example` to `.env`. OS environment variables override `.env`.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AGENT_SUITE_AGENT_ID` / `AGENT_SUITE_ORG_ID` | `huntline-agent-01` / `local-org` | Default identity for watches |
| `HUNTLINE_HOST` / `HUNTLINE_PORT` | `127.0.0.1` / `8002` | HTTP bind address |
| `HUNTLINE_BASE_URL` | derived | Public URL advertised in the Agent Card |
| `HUNTLINE_DB_PATH` | `./huntline.db` | SQLite file |
| `DATABASE_URL` / `HUNTLINE_DATABASE_URL` | – | PostgreSQL DSN (takes precedence over SQLite) |
| `HUNTLINE_DEFAULT_LIMIT` | `10` | Default result limit (1–50) |
| `HUNTLINE_RSS_FEEDS` | – | Comma-separated RSS feed URLs |
| `HUNTLINE_A2A_CARDS` | – | Comma-separated Agent Card URLs |
| `X402_PAY_TO`, `X402_SEARCH_PRICE_MICROS` | – / `0` | Enable x402 payment on `/a2a/tasks` when both set |
| `X402_NETWORK` / `X402_ASSET` | `base-sepolia` / `USDC` | x402 settings |

## PostgreSQL

```bash
uv sync --extra postgres
export DATABASE_URL="postgresql://huntline:huntline@localhost:5432/huntline"
uv run python -m huntline
```

## Docker

Slim multi-stage image (`python:3.12-slim`), non-root user, data in `/data`:

```bash
docker compose up --build                       # SQLite
DATABASE_URL=postgresql://huntline:huntline@postgres:5432/huntline \
  docker compose --profile postgres up --build  # PostgreSQL
```

## Architecture

Clean Architecture: `interfaces → application / infrastructure → domain`. See [ARCHITECTURE.md](ARCHITECTURE.md) and [AGENTS.md](AGENTS.md).

## Development

```bash
uv run ruff check src tests
uv run pytest -v
```

## License

[Apache 2.0](LICENSE)
