# Architecture — `huntline`

`huntline` follows **Clean Architecture** and **Ports & Adapters** on top of PyPI `agent-suite-oss`.

```text
interfaces/ (app.py, container.py, mcp_tools.py, a2a_skills.py, http_routes.py)
   ├── wires connectors, SQLite, probe, webhooks ──▶ infrastructure/
   └── invokes use cases ──────────────────────────▶ application/ (Discovery, Watches, Verification)
                                                           │
                                                           ▼
                                                        domain/ (Entities, Pipeline, URL Policy, Ports)
```

- **Domain (`src/huntline/domain/`)**: Pure schemas, deduplication/scoring pipeline, SSRF URL rules, and `Protocol` ports (`SourceConnector`, `HuntlineRepository`, `TargetProbe`, `AlertDispatcher`).
- **Application (`src/huntline/application/`)**: `DiscoveryUseCases`, `WatchUseCases`, and `TargetVerificationUseCase` composed behind `HuntlineService`.
- **Infrastructure (`src/huntline/infrastructure/`)**: Pluggable `connectors/`, SQLite `HuntlineStore`, and HTTP/webhook `gateways/`.
- **Interfaces (`src/huntline/interfaces/`)**: Composition root (`container.py`), MCP tools, A2A skills, and REST routes assembled in `create_app()`.
