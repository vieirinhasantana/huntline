# AGENTS.md — `huntline` Guide for Coding Agents

## 1. Purpose & Core Consumption
`huntline` is the standalone Open Source opportunity discovery, deterministic qualification radar, and live target verification server (`agent-suite-huntline`). It consumes `agent-suite-oss>=0.2.0` from PyPI (`core_a2a`, `core_mcp`).

## 2. Clean Architecture Folder Map (`src/huntline/`)
Dependencies point strictly **inward**: `interfaces -> application / infrastructure -> domain`.

- **`domain/`** *(zero framework/IO imports)*
  - `entities.py`: `OpportunityDomain`, `SearchCriteria`, `RawOpportunity`, `QualifiedOpportunity`, `WatchRecord`, `WatchDelivery`, `VerificationResult`
  - `pipeline.py`: `canonical_opportunity_hash()`, deterministic `qualify_opportunities()`
  - `url_policy.py`: `validate_http_url()`, SSRF guard `check_target_url_safety()`
  - `ports.py`: `SourceConnector`, `HuntlineRepository`, `TargetProbe`, `AlertDispatcher` (`Protocol`s)
- **`application/`** *(use cases orchestrating domain + ports)*
  - `use_cases/discovery.py`: `DiscoveryUseCases` (`register_connector`, `sync_sources`, `search`)
  - `use_cases/watches.py`: `WatchUseCases` (`create_watch`, `run_watches_once`)
  - `use_cases/verification.py`: `TargetVerificationUseCase` (`verify_target`)
  - `service.py`: `HuntlineService` facade composing all 3 use-case classes
- **`infrastructure/`** *(concrete adapters)*
  - `config/settings.py`: `HuntlineSettings.from_env()` & zero-dependency `.env` loader
  - `connectors/`: `StaticListConnector`, `RSSFeedConnector` (XXE-hardened), `A2ARegistryConnector`
  - `persistence/`: `HuntlineStore` (SQLite), `PostgresHuntlineStore`, and plug-and-play DSN factory `create_huntline_store`
  - `gateways/http_probe.py`: `HttpxTargetProbe` implementing `TargetProbe`
  - `gateways/webhook_alert_dispatcher.py`: `A2AWebhookAlertDispatcher` wrapping `core_a2a.WebhookDispatcher`
- **`interfaces/`** *(composition root + delivery)*
  - `container.py`: `build_container()`
  - `mcp_tools.py`: `register_mcp_tools()`
  - `a2a_skills.py`: `register_a2a_skills()`
  - `http_routes.py`: `build_oss_router()` (`/oss/sync`, `/oss/watches/run`)
  - `app.py`: `create_app()` and `create_app_from_env()` entrypoints
  - `cli.py` / `__main__.py`: CLI runner (`python -m huntline`)

## 3. Where to Implement New Features
- **New connector (e.g., GitHub Jobs, OpenAPI directory):** implement `SourceConnector` under `src/huntline/infrastructure/connectors/` and export it in `src/huntline/__init__.py`.
- **New scoring factor or hard filter:** update `domain/entities.py` and `domain/pipeline.py`.
- **New use case (e.g., pause/delete watch):** add to `application/use_cases/watches.py` + `HuntlineService`, and add repository methods to `domain/ports.py` + `infrastructure/persistence/sqlite_store.py`.
- **New MCP tool, A2A skill, or REST endpoint:** add to `interfaces/mcp_tools.py`, `interfaces/a2a_skills.py`, or `interfaces/http_routes.py`.

## 4. Non-Negotiable Rules
1. Keep `agent-suite-oss>=0.2.0` pointed at PyPI in `pyproject.toml` (never import `perkfold` or `classloom`).
2. Preserve `<!DOCTYPE`/`<!ENTITY` rejection in `RSSFeedConnector` and SSRF IP blocking in `domain/url_policy.py`.
3. `tests/unit/test_architecture.py` enforces layer import direction; Ruff enforces `E, W, F, I, N, UP, B, SIM, C90` (`max-complexity = 12`).

## 5. Verification Commands
```bash
uv run ruff check src tests
uv run pytest -v
```
