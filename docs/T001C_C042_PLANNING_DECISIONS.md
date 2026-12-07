# T-001C · C-04.2 Deterministic Prioritization and Draft Feasibility

## 1. Purpose

C-04.2 adds a deterministic ranking of existing actionable candidates and a post-generation budget assessment for the proposed Action Plan draft.

It does not create or update database records, change Action Plan state transitions, or claim that the whole day is feasible when only the generated draft steps were assessed.

## 2. Data flow

For one draft request:

1. Parse only explicit availability language from the current user message.
2. Reuse the single `LifeEventView` list already loaded by C-04.1.
3. Rank pending/active `action_step` records and eligible pending `deadline` records.
4. Add compact ranked references to the existing `planning_constraints` AI context.
5. Keep the existing 2,000-character context budget. If ranking details must be removed, aggregate candidate count and truncation metadata remain.
6. Generate and validate the model's `ActionPlanCreate` as before.
7. Compare the generated steps' `minutes` sum with the explicitly reported available minutes.
8. Return a response-only `planning_assessment`; it is not written to `action_plans` or `action_plan_steps`.

The same LifeEvent query remains the sole event read for both the C-04.1 constraints and C-04.2 ranking.

## 3. Explicit availability parsing

`parse_user_availability()` accepts a duration only when nearby wording explicitly indicates availability, for example:

- `我今晚只有3小时`
- `我有90分钟可用`
- `可用时间：两个小时`
- `I have 2.5 hours available`

The parser supports Arabic numerals, common Chinese numerals, hours and minutes, and values from 0 through 1,440 minutes.

It deliberately does not treat a bare task duration such as `这份作业需要3小时` or an unqualified phrase such as `我今天有3小时` as available capacity.

Multiple distinct values, range expressions, or values that cannot be converted to whole minutes return `ambiguous`; no value is selected automatically.

## 4. Candidate ranking

Only pending/active action steps and pending deadlines are candidates. Completed/skipped steps are excluded.

### 4.1 Score

The deterministic score is:

`continuity + urgency + importance + native_priority`

| Component | Range | Rule |
|---|---:|---|
| Active-work continuity | 0 or 100 | Active steps receive +100 |
| Deadline urgency | 0–40 | Overdue 40; due within 24h 35; within 72h 28; within 7 days 20; later 10; no due date 0 |
| User-marked importance | 0–30 | Existing Action Step importance 0–3 multiplied by 10; unmarked stays `null` |
| Native priority | 0–15 | Action Step low/medium/high maps to 5/10/15; DDL priority 0–5 maps to 0/3/6/9/12/15 |

Difficulty is not subtracted from task value. It is preserved as an execution-burden signal so the model can recommend decomposition or buffer time.

The score is a transparent ordering heuristic, not a probability of completion or a claim of optimal scheduling.

### 4.2 Duplicate and hierarchy handling

- A pending DDL already materialized by a pending/active Action Step is not emitted as a second candidate.
- A milestone with a returned pending child is not emitted as a separate workload candidate.
- A top-level DDL without a visible pending child remains `unclassified`; it can be reviewed by urgency but must not be assumed to be an independent workload item.
- DDL effort remains unknown because the current DDL contract has no estimate field.

The prompt receives compact `(kind, id, score, reasons)` references and resolves details from the already-present Action Plan/DDL context. It must not invent missing effort estimates.

## 5. Draft feasibility

`DraftFeasibilityAssessment` compares only the proposed draft's own steps:

`estimated_minutes = sum(step.minutes)`

| Status | Meaning |
|---|---|
| `within_reported_budget` | Proposed step total does not exceed the explicitly reported minutes |
| `over_capacity` | Proposed step total exceeds the reported minutes; overrun is returned |
| `not_assessable` | Availability is missing or ambiguous |

The assessment scope is explicitly `generated_steps_only`. It does not include every existing task, unestimated DDL, or a subtraction of schedule blocks from the user's stated total. It therefore must not be presented as proof that all of today's obligations are feasible.

The deterministic layer does not silently delete, shorten, or reorder the model's steps. It reports over-capacity so the user and UI can make the trade-off visible.

## 6. API and persistence compatibility

- `ActionPlanDraftResponse` gains an optional `planning_assessment` field.
- `ActionPlanCreate`, database schemas, migrations, and Action Plan state transitions are unchanged.
- The assessment is response-only; `create_plan()` continues to persist only the existing Action Plan fields.
- Existing clients may ignore the additive response field.
- No frontend changes are included in this backend slice.

## 7. Failure and budget behavior

- Availability parsing failure does not block draft generation; it yields `unknown`/`not_assessable`.
- Candidate ranking failure does not discard the C-04.1 constraint report.
- Constraint/context failure retains the existing explicit fallback behavior.
- Priority candidate details are trimmed after high-value context; total candidate count and `truncated`/`omitted_count` remain.
- If the provider fails, the honest `source="template"` response still includes a deterministic assessment of that template.

## 8. Files

Modified:

- `backend/app/schemas/action_plan.py`
- `backend/app/services/action_plan_ai_service.py`
- `backend/app/services/action_plan_context_service.py`
- `backend/app/prompts/action_plan.md`
- `backend/tests/service/test_action_plan_constraints_integration.py`

Added:

- `backend/app/schemas/planning_decision.py`
- `backend/app/services/planning_decision_service.py`
- `backend/tests/unit/test_planning_decision_service.py`
- `backend/tests/service/test_action_plan_decision_integration.py`
- `docs/T001C_C042_PLANNING_DECISIONS.md`

## 9. Acceptance

The isolated source-based validation run covers:

- strict Chinese/English availability parsing, bare-duration rejection, zero-time budgets, ranges and conflicting values;
- active-work continuity, deadline urgency, native-priority mapping and user-marked importance;
- difficulty preservation without devaluing the task;
- materialized DDL and milestone de-duplication;
- known/unknown/ambiguous feasibility outcomes;
- response assessment on AI and template paths;
- one shared LifeEvent read and context-budget trimming;
- C-04.1 constraints and context regression tests.

The source-based isolated validation harness completed **44 passed** across the C-04.2 unit/integration tests and the C-04.1 constraint/context regression tests. This is not a substitute for running the full suite in the user's actual project environment.

The patch must still be applied to the user's `d007c89` worktree and the full project test suite run there before commit.
