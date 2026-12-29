# Draft Refresher (dr) Specification

Status: implementation specification, version 0.1.0.

## 1. Purpose and scope

`dr` is a reusable Kimi Code plugin and Microsoft Word add-in for Chinese bond and ABS deal teams. It automates 刷底稿 through two workflows:

1. Periodic refreshes after annual, semi-annual, or quarterly financial reports.
2. New-issuer drafting from prior-deal documents and controlled abstract templates.

Target document families are 计划说明书、标准条款、监管协议、托管协议、尽调报告. Every document retains its own purpose, institution-specific clauses, evidence, and review workflow.

Hard requirements:

- Chinese user interface and Chinese deliverables using deal-specific ABS terminology.
- Microsoft Word only; WPS is excluded.
- Native Word Track Changes for every inserted, deleted, replaced, and table edit.
- Immediate alerts for unexplained same-scope conflicts, with independent work continuing.
- Unlimited human waiting time for conflict decisions and bounded automated retries.
- Source-linked edits, cross-document consistency, and final-export controls.
- Intermediate filename `原文件名_更新中.docx` while unresolved work remains.

## 2. Repository contract

Version-controlled assets:

- `AGENTS.md`, `dr-spec.md`, and project `skills/`
- `plugins/managed/dr/source/` for reusable implementation conventions
- `plugins/managed/dr/` plugin source and `plugins/managed/dr/tests/`
- `Reviewed documents/` and `synthetic data/`

Machine-local assets include `config.toml`, `mcp.json`, credentials, `.dr/`, sessions, logs, caches, temporary files, third-party plugins, and machine-local indexes. The Git whitelist also excludes `原材料/`, `培训资料/`, `architecture/`, and the root accounting textbook unless explicitly changed later.

Only reviewed documents and synthetic data may enter versioned fixtures. Git tracks files, not empty directories.

## 3. Architecture

Use central control with local Word execution:

- A Python controller owns structured deal state, transitions, issues, approvals, and package versions. Kimi Code personal-computer delivery uses workstation-local SQLite; a firm-hosted deployment uses transactional PostgreSQL.
- Raw Word files and content-addressed artifacts stay on the analyst’s macOS or Windows workstation.
- A portable Python worker polls the controller, writes native Open XML revisions, verifies the saved DOCX, registers its hash, and opens verified output in Microsoft Word. Kimi Code starts this worker through `controller/dr.py worker`.
- A C#/.NET Framework 4.8 VSTO add-in remains available as a Windows task pane and Word COM execution frontend.
- Local workers use authenticated outbound controller requests, device registration, and fencing tokens. A production deployment additionally uses mutual TLS and short-lived credentials.
- Deterministic code owns state transitions, calculations, hashes, gates, and export eligibility. LLM specialists classify, map, and draft only inside structured role contracts and source evidence. Agent calls return schema-bound JSON that is persisted and validated by controller code before execution continues.

Local Kimi Code delivery targets macOS and Windows with desktop Microsoft Word. The first production validation target remains Windows 11 with 64-bit Microsoft 365 desktop Word.

## 4. Canonical state and evidence

The controller stores versioned records for:

- `Deal` and `Participant`, including 原始权益人、特定原始权益人、实际融资人、增信机构、重要现金流提供方、管理人、资产服务机构、监管银行、托管人.
- `SourceDocument` and immutable `SourceVersion`: local path reference, document type, entity, accounting scope, period, unit, audit status, SHA-256, and ingestion version.
- `Fact` and `FactVersion`: metric, entity, consolidated/parent-only/adjusted scope, point-in-time/YTD/full-year period, source cell or passage, unit, sign convention, and approval status.
- `AliasMapping`: approved mappings between accounting names and underwriting terminology.
- `Dependency`: source-to-fact, fact-to-calculation, calculation-to-narrative, and fact-to-document-location links.
- `EditOperation`: target, semantic location, old/new value, evidence, generator, review requirement, and idempotency key.
- `Artifact`: workstation-local content address, SHA-256, Word revision count, version, verification status, and quarantine status.
- `Issue`, `Approval`, `Run`, `WorkerLease`, `PackageVersion`, and append-only `Event`.

Every edit must bind to evidence and an exact semantic target. Agents submit proposals; only controller code commits authoritative state.

## 5. Roles

- **Deal-team member:** any authorized member may resolve issues, approve a rebase, and approve completion. Every decision records actor, evidence, and timestamp.
- **Orchestrator:** checks eligibility, dispatches specialists, commits transitions, routes issues, controls repairs, and blocks finalization.
- **Source & Evidence specialist:** classifies documents, extracts evidence, detects versions, and binds cells/passages.
- **Accounting & Deal-Model specialist:** reconciles entity/scope/period/unit/metric definitions, aliases, adjustments, and dependencies.
- **Generator lead:** coordinates the five document generators and integrates one candidate package.
- **Document generators:** 计划说明书、标准条款、监管协议、托管协议、尽调报告 specialists working from the same deal graph.
- **Word Execution specialist:** validates local Open XML batches on macOS or Windows and returns structured artifact hashes and revision evidence.
- **Critic lead:** obtains fresh reports from Data & Evidence, Robustness, Execution, and Risk & Controls critics for every candidate.
- **Reconciliation worker:** classifies pending/running/verified/missing/inconsistent work and restores a safe schedule after interruption.

Builders cannot self-approve. All mandatory critics must return reports bound to the active run and candidate.

## 6. State machine

Coarse run states:

- `CREATED`
- `ACTIVE`
- `READY_FOR_APPROVAL`
- `COMPLETED`
- Side states `PAUSED`, `REBASING`, `RECOVERY_REQUIRED`
- Terminal states `EXHAUSTED`, `CANCELLED`

Run and document stages:

`INGEST → MODEL → GENERATE → APPLY → GATE → CRITIQUE → REPAIR → APPROVE → EXPORT`

`REPAIR` returns to the affected earlier stage. Each transition requires an idempotency key, an atomic `state_revision` increment, and an appended event.

Fact/document branches use `PENDING`, `ELIGIBLE`, `RUNNING`, `BLOCKED`, `STALE`, `SUCCEEDED`, and `FAILED` so unrelated work can continue.

Issues use `OPEN → IN_REVIEW → RESOLVED_PENDING_RECHECK → CLOSED`. A user decision does not close an issue until dependent updates pass deterministic gates and critic review.

Artifacts use `PENDING`, `VERIFIED`, `STALE`, and `QUARANTINED`. Late or duplicate results never replace current work.

Conflict procedure:

1. Immediately display a Chinese alert with values, sources, affected text, and dependents.
2. Block affected branches and continue independent branches.
3. Wait indefinitely for a deal-team decision without consuming automated retry budgets.
4. Record the decision, refresh dependents, and re-run gates and critics before closure.

## 7. Word execution and output

- Operate on a versioned copy and preserve original files and hashes.
- Enable native change tracking for every edit and preserve existing revisions/comments. The VSTO worker uses Word COM; the portable worker writes standards-based `w:ins`, `w:del`, and table revision elements directly into DOCX story parts.
- Use semantic ranges and pre/post hashes to relocate content safely. The portable worker rejects unsupported structures instead of damaging complex content.
- Update tables, narrative, headers, footers, and footnotes. The VSTO worker refreshes fields through Word; the portable worker sets `updateFields` so Word refreshes fields when displaying the document.
- Keep `更新中` in the filename until all accuracy-affecting issues are resolved.
- Final export requires resolved conflicts, complete required evidence, refreshed dependents, complete critic coverage, and deal-team approval.
- Preserve a native tracked-changes final document. A clean derivative is produced only after approval through Word; the tracked original remains retained.
- Reopen and inspect saved artifacts structurally, verify their hashes, and exercise real Microsoft Word display in end-to-end release tests. A successful COM call, ZIP write, or file’s existence is not verification.

## 7.1 中文完整场景演示

- Provide two full-size synthetic ABS cases with five old documents each: 计划说明书、标准条款、监管协议、托管协议、尽调报告. Preserve the source chapter, clause, paragraph, and table structure rather than substituting lightweight sample documents.
- Source documents contribute their full structure and reusable drafting content. Replace real organizations and aliases, personnel, contact details, accounts, metadata, comments, embedded content, and sensitive images. Detect and reject real-name remnants.
- Generate random but reproducible participant changes, reporting-period updates, financially balanced data, and project parameters. Present key old/new values in Chinese and the complete mapping in Excel before refreshing.
- Store a reusable baseline containing only desensitized values. `demo-variant` generates another random update scenario against the same full old documents without changing the baseline case.
- Keep the original old documents unchanged. Compute non-overlapping paragraph-and-character coordinate updates rather than global find-and-replace, apply precise native Word revisions through the real controller and portable worker, continue independent documents after a failure, and report Chinese per-file status and revision counts.
- The Kimi Code demo skill pauses for user confirmation after presenting new data and opens selected verified Word artifacts on request.

## 8. Recovery and selective rebasing

- **Controller crash:** recover committed state/events transactionally and reconcile submissions.
- **Word/add-in crash:** fence the worker lease, reopen the last verified artifact, inspect revisions, and retry only incomplete idempotent batches.
- **Network interruption:** stop new authoritative edits and approvals; cached status may remain visible. Reconcile before resuming.
- **Stale worker:** expire leases and enforce fencing tokens.
- **Late/duplicate result:** quarantine without consuming the current retry budget.
- **Package mismatch:** block automatic continuation until the original package is restored or an explicit migration passes.
- **State/artifact mismatch:** enter `RECOVERY_REQUIRED` and quarantine inconsistent artifacts.

Source or target changes trigger selective rebasing:

1. Create a new version from the changed hash.
2. Compute affected facts, documents, calculations, and narrative.
3. Mark only affected branches `STALE`.
4. Require deal-team approval for the rebase.
5. Rebuild and re-review affected branches while preserving unaffected verified work.

## 9. Verification

Automated tests cover:

- Entity/scope/period/unit/metric validation, aliases, lineage, formulas, dependency invalidation, hashes, and idempotency.
- Legal and illegal transitions, critic coverage, retry/round exhaustion, and final-export gates.
- Concurrent writers, leases, fencing, duplicates, late deliveries, crashes, corrupt traces, missing artifacts, and package mismatch.
- Native Word text/table revisions, comments, formatting, merged cells, headers, footnotes, images, and TOC.
- Chinese task-pane conflict alerts, evidence inspection, decisions, rebase approval, and final approval.

Domain replays:

- 大禹 deal-term/counterparty updates across 计划说明书、标准条款、监管协议、托管协议.
- 项城 Q1 periodic updates into 计划说明书 and 尽调报告 using validated baseline mappings.
- Synthetic new-issuer transformation across all five document families with prior-issuer remnant detection.
- Negative cases for scope mismatches, aliases, negative components, manual overrides, missing evidence, and external edits.

Release acceptance requires Python tests, .NET tests, static checks, domain replays, plugin registration/reload, and real macOS and Windows Word end-to-end scenarios on the exact deliverables.

## 10. Guided improvements and versioning

`/dr:start` opens a two-option Chinese operation menu before executing any file operation: the complete random-update scenario first and input-file update second. Input-file update accepts natural-language change requests, reports every exact or ambiguous source location, checks whether affected Chinese factual claims still hold, and executes only user-approved data and wording changes through coordinate-bound native Word revisions. Verified user-facing Word outputs are additionally exported to a timestamped Downloads folder for easy access while internal databases and manifests remain in project runtime state. Other capabilities remain available through their independent commands. Menu interactions use clickable questions when available and numbered Chinese choices otherwise.

`/dr:evo` captures user improvement requests and turns them into bounded, reviewable changes. Implementation requires explicit user approval before edits, baseline preservation, regression and Chinese behavioral verification, and a separate adoption decision. Existing runs remain bound to their original package version; unverified or declined proposals do not change the active plugin.

## 11. Build and verification commands

Install the pinned controller dependencies into the machine-local environment:

```bash
python3 -m venv .dr/venv
.dr/venv/bin/python -m pip install -e "plugins/managed/dr[dev]"
```

Run all controller, API, ingestion, generator, critic, recovery, manifest, and available domain-replay tests:

```bash
.dr/venv/bin/python -m pytest -q plugins/managed/dr/tests
```

Run the controller and exercise its CLI:

```bash
DR_DATABASE_URL="sqlite+pysqlite:///.dr/dr.db" DR_API_TOKEN="local-test-token" \
  .dr/venv/bin/python -m uvicorn main:app --app-dir plugins/managed/dr/controller \
  --host 127.0.0.1 --port 8765

DR_CONTROLLER_URL="http://127.0.0.1:8765" DR_API_TOKEN="local-test-token" \
  .dr/venv/bin/python plugins/managed/dr/controller/dr.py start synthetic-deal
DR_CONTROLLER_URL="http://127.0.0.1:8765" DR_API_TOKEN="local-test-token" \
  .dr/venv/bin/python plugins/managed/dr/controller/dr.py status RUN_ID
DR_CONTROLLER_URL="http://127.0.0.1:8765" DR_API_TOKEN="local-test-token" \
  .dr/venv/bin/python plugins/managed/dr/controller/dr.py resume RUN_ID
DR_CONTROLLER_URL="http://127.0.0.1:8765" DR_API_TOKEN="local-test-token" \
  .dr/venv/bin/python plugins/managed/dr/controller/dr.py cancel RUN_ID \
  --actor "local-tester" --reason "verification complete"
```

On macOS or Windows, `controller/dr.py serve` starts the workstation-local controller without manual `PYTHONPATH` setup. After creating a run and a submission, process it and open the verified artifact in Microsoft Word:

```bash
.dr/venv/bin/python plugins/managed/dr/controller/dr.py worker RUN_ID --once --open
.dr/venv/bin/python plugins/managed/dr/controller/dr.py open ARTIFACT_PATH
```

Omit `--once` to keep polling and sending heartbeats. `DR_ARTIFACT_DIR` overrides the platform-specific local artifact directory.

Generate two complete synthetic cases and refresh a selected case after reviewing its Chinese data preview:

```bash
.dr/venv/bin/python plugins/managed/dr/controller/dr.py demo-data "synthetic data/完整场景演示" --seed 20261229
.dr/venv/bin/python plugins/managed/dr/controller/dr.py demo-refresh "synthetic data/完整场景演示/案例A" --output-dir ".dr/demo-results/案例A"
.dr/venv/bin/python plugins/managed/dr/controller/dr.py demo-variant "synthetic data/完整场景演示/案例A" --seed 998877
```

The data command rejects nonempty output directories. The refresh command writes Chinese JSON and Markdown summaries and preserves all ten old source documents.

On the Windows Word target, build and test the optional VSTO add-in:

```powershell
msbuild plugins/managed/dr/worker/DrWordAddIn/DrWordAddIn.sln /p:Configuration=Release
dotnet test plugins/managed/dr/worker/DrWordAddIn/DrWordAddIn.Tests/DrWordAddIn.Tests.csproj --filter "TestCategory!=WordIntegration"
$env:DR_RUN_WORD_TESTS = "1"
dotnet test plugins/managed/dr/worker/DrWordAddIn/DrWordAddIn.Tests/DrWordAddIn.Tests.csproj --filter "TestCategory=WordIntegration"
```

Install and inspect the plugin in an isolated Kimi home with an already configured model:

```bash
KIMI_CODE_HOME="$PWD/.dr/kimi-home" kimi -p "/plugins install $PWD/plugins/managed/dr"
KIMI_CODE_HOME="$PWD/.dr/kimi-home" kimi -p "/plugins info dr"
KIMI_CODE_HOME="$PWD/.dr/kimi-home" kimi -p "/plugins reload"
```

Actual VSTO compilation, desktop Word COM behavior, task-pane behavior, and `/plugins info dr` require their respective Windows Word and configured-Kimi environments.
