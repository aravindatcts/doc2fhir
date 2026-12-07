# Quality gates — reference setup

These are proposed tools and commands, not installed CI configuration. Confirm actual scripts, environment, and package manager. Add required checks to the existing CI only after reviewing the baseline. New projects can select the defaults below.

| Concern | Python | React / TypeScript |
| --- | --- | --- |
| Formatting/lint | Ruff | ESLint + Prettier (or existing equivalent) |
| Types | mypy or Pyright | TypeScript strict + tsc noEmit |
| Unit/integration | pytest | Vitest + Testing Library |
| Architecture | Import Linter or architecture tests | ESLint restricted imports / dependency-cruiser |
| Contracts | OpenAPI schema diff and client generation | generated client drift check |
| Security | pip-audit, secret scanner, SAST | package-manager audit, secret scanner, SAST |
| End-to-end | API integration, real test DB where applicable | Playwright |

Example commands (run only when configured, from appropriate project directory):
```sh
ruff check .
ruff format --check .
mypy src
pytest
lint-imports
npm run lint
npm run typecheck
npm run test:ci
npm run build
npm run test:e2e
```
For a Vite frontend, configure `typecheck` to check application and relevant project references, `test:ci` to run Vitest non-interactively, and `test:e2e` to run Playwright in a configured environment. Use the repository's package manager instead of npm when applicable.

## Required gate policy
- CI fails on new lint/type/test/architecture errors and unapproved contract drift. Require green checks before merge; make checks required via branch protection.
- Test changed business decisions and failure paths; inspect coverage of critical branches. Set risk-based coverage thresholds after measuring baseline; do not chase a number via meaningless tests.
- Define architecture checks for forbidden imports (including indirect where possible), cycles, and public module boundaries. Test that the checks detect a deliberately introduced violation in a disposable branch/worktree, then revert it.
- Verify migration against disposable DB; verify authorization with positive and negative cases. Use synthetic fixtures, never production patient/customer data.
- Fail or explicitly triage security findings under team policy; do not automatically apply breaking dependency fixes. Pin dependencies using lockfiles.
- Store CI artifacts for review; distinguish not run, passed, failed, and blocked. Never report an unexecuted command as passing.
