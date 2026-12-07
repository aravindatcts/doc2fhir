# Reference architecture (adapt to existing repository)

Suggested greenfield layout; FastAPI and React SPA are reference choices, not mandatory replacements.

```text
backend/
  pyproject.toml
  src/app/
    bootstrap.py                 # composition root / dependency injection
    main.py                      # HTTP startup
    modules/
      orders/                    # example business capability
        domain/                  # entities, invariants, value objects
        application/             # use cases, ports, application DTOs
        infrastructure/          # SQL/HTTP adapters, persistence models
        presentation/            # routers, request/response schemas
    shared/                      # small stable cross-cutting primitives
  tests/                         # unit, integration, contract, architecture
frontend/
  src/
    app/                         # routes, providers, app initialization
    pages/                       # route-level composition
    features/orders/
      api/                       # typed calls + query/mutation hooks
      components/                # feature UI
      hooks/                     # UI orchestration
      model/                     # types, pure transforms and local state
      index.ts                   # public entry point (when useful)
    shared/                      # UI primitives, HTTP client, generic utilities
    generated/                   # generated contract/client if used
  tests/                         # integration and E2E (or colocated unit tests)
```

## Dependency policy
- Domain: standard library and explicitly approved pure dependencies only. No infrastructure or presentation references, including indirect imports.
- Application: domain and its own ports; infrastructure and presentation depend inward. Concrete wiring lives only in bootstrap/composition modules.
- Business modules collaborate through narrow public application interfaces; no importing another module's persistence models or private internals. Avoid shared mutable DB ownership; document exceptions.
- Frontend: app/pages -> features -> shared; shared never imports features/pages/app. Cross-feature workflows are composed at a higher level or via an explicit stable contract; no cross-feature private imports. Generated API client may be used via shared transport or feature API adapters.
- Runtime flow is not the same as source dependency direction. A use case can call a DB adapter through an interface it owns.

## Example: create order
1. React form handles display, local input and interaction. A feature mutation calls a typed API.
2. HTTP endpoint validates transport fields and resolves authenticated actor; invokes CreateOrder.
3. Use case checks resource permissions, calls domain behavior and persists through a port in one defined transaction.
4. Adapter translates domain objects to persistence rows and returns results; endpoint maps to response schema.
5. React updates/invalidates server cache and renders success or actionable errors.

Do not create four layers for a trivial pass-through read unless needed. Do not enforce arbitrary file-length limits; split when responsibility or readability requires it. Choose complexity according to business rules and anticipated change, not folder count.

## ADR template
Title / Status / Context / Constraints / Options / Decision / Consequences / Validation / Reversal or migration plan.
