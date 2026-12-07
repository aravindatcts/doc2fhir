# AI engineering governance starter pack

For Google Antigravity and Claude Code; Python + React + TypeScript. Copy/merge into your repository root, including hidden folders. Do not overwrite existing instructions blindly. AGENTS.md is canonical; CLAUDE.md imports it. Both skill trees are identical to support either agent; maintain .agents/skills as source and mirror updates into .claude/skills. If only using Antigravity, omit .claude/ and CLAUDE.md.

## Install
1. Review AGENTS.md and merge with existing project constraints. Copy docs and the appropriate hidden skill folders. Commit reviewed files to version control.
2. Open the repository root in Antigravity. Inspect Customizations > Skills (or equivalent skill picker in your installed version); check that the 11 skills are visible. Claude Code: start a new session and verify memory and skill list. Older Antigravity versions may use .agent/skills instead.
3. Start with the prompt below. Approve architecture changes and enforcement configuration only after inspecting the baseline report.

## Initial audit prompt
> Read AGENTS.md and use architecture-design, security-review and code-review. Inspect the existing codebase without editing. Map Python and React/TypeScript modules, source dependencies, API contracts, state ownership, tests and CI. Identify violations with file/line evidence, severity, and remediation. Separate actual defects from missing checks and optional improvements. Recommend an incremental modernization plan, preserving existing functionality. Propose executable quality gates and list exact repository-native commands. Do not install dependencies, change files or claim checks passed without running them. Return the report for approval.

## Typical usage
- `/implement-feature` — implement a vertical slice against acceptance criteria.
- `/architecture-design` — review module boundaries before a major design change.
- `/code-review` — review the diff before committing.
- `/security-review` — audit a sensitive change.

If slash invocation is unavailable, name the skill explicitly in a natural-language prompt. Do not depend on model compliance alone: implement CI checks from docs/engineering/quality-gates.md and required branch protection. This package does not install libraries, modify CI, scaffold an app, or run tests against your code. The folder layout is a recommendation, not a mandate.

## Source references and optional upstream skills
- Google Antigravity rules: https://antigravity.google/docs/rules/
- Google Antigravity skills: https://antigravity.google/docs/skills/
- Claude Code project memory: https://code.claude.com/docs/en/memory
- Vercel React best practices and composition: https://vercel.com/docs/agent-resources/skills
- React documentation: https://react.dev/learn
- FastAPI documentation: https://fastapi.tiangolo.com/tutorial/bigger-applications/
- Import Linter: https://import-linter.readthedocs.io/

The included instructions are custom authored; no third-party skills or executable dependencies are bundled. Review upstream skill contents and version applicability before installing any additional skills.
