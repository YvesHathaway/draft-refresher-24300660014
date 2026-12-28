# dr repository guide

## Folder structure and roles

- `dr-spec.md`: product and engineering specification for dr.
- `skills/`: project-owned reusable skills.
- `plugins/managed/dr/source/`: shared Python domain and controller source code.
- `plugins/managed/dr/controller/`: controller API, CLI, and deployment entry points.
- `plugins/managed/dr/worker/`: Windows VSTO add-in and Word execution source.
- `plugins/managed/dr/tests/`: dr plugin tests and test fixtures.
- `Reviewed documents/`: documents explicitly approved for version control.
- `synthetic data/`: synthetic inputs and expected outputs suitable for version control.
- `plugins/managed/` (all entries except `dr/`): machine-local third-party plugins.
- `config.toml`, `mcp.json`, and `credentials`: machine-local configuration and secrets.
- `.dr/`, `sessions/`, `logs/`, `caches/`, `tmp/`, `temp/`, `index/`, and `indexes/`: local runtime state, temporary output, and indexes.
- `原材料/`, `培训资料/`, `architecture/`, and the root accounting textbook: local reference inputs outside the Git whitelist.

## Repository boundaries

- Preserve the whitelist in `.gitignore`.
- Commit only project-owned files and approved reviewed or synthetic assets.
- Use reviewed or synthetic data for tests; do not place confidential deal materials in versioned test fixtures.
- Place dr implementation and tests in their designated plugin folders.
