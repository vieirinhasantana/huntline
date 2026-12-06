# huntline (Open Source)

Serviço independente de **descoberta, varredura e qualificação de oportunidades** para agentes de IA via **MCP** e **A2A**.

## Recursos

- Conectores plugáveis locais (`StaticListConnector`, `RSSFeedConnector` com bloqueio de DTD/XXE e `A2ARegistryConnector`).
- Pipeline de deduplicação por hash canônico, filtros duros determinísticos e pontuação de aderência (`fit_score` `0..100`).
- Watches contínuos com notificações A2A via webhook e revalidação em tempo real (`huntline_verify_target`) com proteção contra URLs/IPs privados.
- Servidor Dual-Protocol (`stdio` / Streamable HTTP em `/mcp` + A2A em `/.well-known/agent-card.json` e `/a2a/tasks`).
- Configuração completa via `.env` / variáveis de ambiente (`HuntlineSettings` + `create_app_from_env`), incluindo `HUNTLINE_DEFAULT_LIMIT`, feeds RSS/A2A e cobrança x402 opcional.

## Configuração e Execução Local

Copie `.env.example` para `.env` antes de configurar variáveis locais (nunca versione `.env`):

```bash
cd huntline
cp .env.example .env
uv sync
uv run python -m huntline
```

Para executar testes e lint:

```bash
uv run pytest -v
uv run ruff check src tests
```

## Banco de Dados Plug-and-Play (SQLite ou PostgreSQL)

Por padrão, o `huntline` usa SQLite local (`HUNTLINE_DB_PATH=./huntline.db`). Para trocar para PostgreSQL **sem alterar código**, basta instalar o extra `postgres` e definir `DATABASE_URL` (ou `HUNTLINE_DATABASE_URL`):

```bash
uv sync --extra postgres
export HUNTLINE_DATABASE_URL="postgresql://huntline:huntline@localhost:5432/huntline"
uv run python -m huntline
```

## Docker (`python:3.12-slim`)

Build e execução multi-stage leve (SQLite padrão ou com profile PostgreSQL):

```bash
cd huntline
# SQLite (padrão)
docker compose up --build
# PostgreSQL plug-and-play
DATABASE_URL=postgresql://huntline:huntline@postgres:5432/huntline docker compose --profile postgres up --build
```
