# Engineering constitution — Python / React / TypeScript

## Mission and scope
Deliver correct, secure, maintainable software with explicit boundaries and minimal complexity. Treat this file as the shared project constitution. For an existing repository, inspect its actual architecture and tooling first; do not impose this reference layout or undertake a rewrite without approval. Follow established ADRs; surface conflicts before changing them.

## Non-negotiable architecture
- Default for a new application: modular monolith, business-capability modules, vertical use-case slices, selective Clean/Hexagonal Architecture. Use a simple transaction script for trivial CRUD; add domain objects, ports and adapters only where they solve a real problem.
- Backend dependency direction: presentation -> application -> domain; infrastructure implements application/domain-owned ports. The composition root wires concrete adapters. Domain imports no web framework, ORM, external SDK or application layer. Application imports no concrete infrastructure or HTTP framework. Avoid cycles and cross-module private imports.
- HTTP handlers handle transport, validation, identity context and response mapping; use cases coordinate business behavior and transaction boundaries. Domain owns invariants. Adapters own persistence and external IO. Do not return ORM objects as API contracts.
- Frontend: feature-first organization; pages compose features, components render UI, hooks coordinate UI behavior, API modules handle network IO, pure functions express client-side transformations. Server state is not duplicated into global UI state. Backend owns authorization and authoritative business decisions.
- API contracts are explicit, versioned when incompatible changes require it, and validated at runtime. Prefer generated TypeScript types/client from OpenAPI when available. Never hand-edit generated files.
- Do not create microservices, event buses, generic repositories, CQRS infrastructure, inheritance trees or new dependencies merely to satisfy a pattern. Record material architectural decisions as ADRs.

## Code quality
- Favor SOLID where useful, simple composition, explicit dependencies, intention-revealing names, small cohesive units, and predictable side effects. Avoid speculative abstractions, duplicate business rules, hidden globals, and catch-all utility modules.
- Python: annotate public functions and boundaries; use explicit types and exceptions. Prefer dataclasses/value objects for pure domain types and validated schemas for IO. No unbounded retries, blocking IO in async handlers, bare except, or silent failure.
- TypeScript: strict mode for new projects; no unjustified `any`, unsafe casts, ignored compiler errors, or non-null assertions. Treat external data as unknown until validated. React rendering must be pure; use effects for external synchronization, not routine derived state. Prefer accessible native elements and composition.
- Secrets, personal information and tokens must not be committed or logged. Authorize access to each resource server-side. Validate input, use parameterized persistence, bound external calls and avoid exposing internals in errors. Do not transmit project data externally without authorization.

## Engineering loop (for every substantive change)
1. Inspect instructions, relevant code, tests, contracts and configuration. Identify existing patterns and run baseline checks when feasible.
2. State acceptance criteria, scope, impacted layers, and risks. For material changes, propose a plan and document alternatives; seek approval for destructive, breaking, dependency or architecture changes when not already authorized.
3. Make the smallest coherent vertical change. Add regression tests; for new behavior prefer failing test -> implementation -> refactor where practical.
4. Run repository-native formatting, linting, type checking, relevant unit/integration/contract tests, and applicable architecture/security checks. Fix failures caused by the change; disclose unrelated baseline failures. Run browser/E2E checks for significant UI workflows when feasible.
5. Review the diff against the constitution and acceptance criteria. Never weaken tests, types, lint, permissions or validation to manufacture success. Do not claim checks ran if they did not.
6. Report changed files, rationale, actual commands/results, assumptions, remaining risks and follow-up work. Update relevant docs/contracts/ADRs if behavior changes.

## Skills and tooling
Use the matching repository skill for architecture, backend, frontend, API contracts, data, testing, security, debugging, observability and review. Discover commands from pyproject.toml, package.json, lockfiles, CI and repository documentation; do not invent scripts. See docs/engineering/architecture.md and docs/engineering/quality-gates.md for reference guidance. No production credentials, destructive migrations, deployment or git push without explicit authorization.
