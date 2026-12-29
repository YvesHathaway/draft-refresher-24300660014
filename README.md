# Draft Refresher (dr)

**Author:** 黄裕洋, 24300660014 · Data Science 2026 Final Project
**Repository:** https://github.com/YvesHathaway/draft-refresher-24300660014

Team and workflow report: [docs/team_workflow.md](docs/team_workflow.md)

## The company

Draft Refresher is an AI-native service for **ABS (资产支持专项计划) execution teams at Chinese securities firms**. It performs 刷稿: updating a full document set for a new reporting period, or filling templates with a new project's information. Interaction and deliverables are in Chinese; the underlying code is in English.

## The problem

Every figure must be exactly right, and its accounting and economic interpretation must stay complete. One changed number has to be traced by hand through the whole document set, including every related calculation and statement. This is slow, repetitive and easy to get wrong.

## The product

**The customer provides** the existing documents plus either an update basis (new financials, parameters) or a plain-Chinese change request.

**The customer receives**
- Updated Word copies with native Track Changes. Originals are not modified.
- A per-file status and revision-count summary.
- A preview of old and new values before anything is edited.
- A list of locations for each requested change, so ambiguous matches are confirmed by a person.

**The customer uses it** in Kimi Code: `/dr:start`, choose a mode, review the proposed changes, confirm, then accept or reject revisions in Word.

The target document families are 计划说明书, 标准条款, 监管协议, 托管协议 and 尽调报告.

## How quality is judged

These are acceptance criteria, not measured results.

| Criterion | Target |
|---|---|
| Numerical accuracy | Every changed figure matches its source or recalculation |
| Coverage | No stale value, period or prior-deal name remains |
| Traceability | Every edit links to evidence and appears as a Word revision |
| Fidelity | Structure, formatting and existing comments are preserved |
| Safety | No unexplained same-scope conflict at final approval |
| Effort | Less reviewer time than a manual refresh of the same set |

## Setup and run

Requires Python 3.11+, Kimi Code with a configured model, and desktop Microsoft Word (WPS is not supported). Python dependencies are listed in `plugins/managed/dr/pyproject.toml`.

```bash
python3 -m venv .dr/venv
.dr/venv/bin/python -m pip install -e "plugins/managed/dr[dev]"
.dr/venv/bin/python -m pytest -q plugins/managed/dr/tests
```

Install the plugin from inside Kimi Code:

```
/plugins install <full path to>/plugins/managed/dr
/plugins reload
/dr:start
```

Command-line demo (start the server in one terminal, run the rest in another):

```bash
.dr/venv/bin/python plugins/managed/dr/controller/dr.py serve
.dr/venv/bin/python plugins/managed/dr/controller/dr.py demo-data "<output folder>" --seed 20261229
.dr/venv/bin/python plugins/managed/dr/controller/dr.py demo-refresh "<output folder>/案例A" --output-dir ".dr/demo-results/案例A"
```

`demo-data` needs the five historical templates, which may not be included in this repository.

## File guide

All paths are under `plugins/managed/dr/` unless noted.

| Path | Contents |
|---|---|
| `dr-spec.md` (root) | Full specification |
| `agents/` | Role definitions |
| `skills/`, `commands/` | Kimi Code workflows and entry points |
| `source/dr_controller/` | State, gates, recovery, Word engine, synthetic data |
| `controller/` | API server and command-line tool |
| `references/` | Terminology, state machine, proposal schema, review rubric |
| `worker/DrWordAddIn/` | Optional Windows Word add-in (C#) |
| `tests/` | Automated tests |

## Data safety

Internship material was used during development to model real working conditions; those files are not pushed to Git. Test templates use de-identified, industry-standard structures, and update data is randomly generated.
