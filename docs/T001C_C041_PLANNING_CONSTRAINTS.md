# T-001C · C-04.1 Deterministic Planning Constraints

## 1. Purpose

C-04.1 introduces a deterministic, read-only constraint analysis layer for Action Plan draft generation. It converts the existing `LifeEventView` projection into typed facts that the LLM must respect.

It does not perform task scheduling/optimization, write domain data, add database tables, or replace existing domain state machines.

## 2. Data flow

For one Action Plan draft request:

1. `get_today_context()` obtains the existing Today payload used by the current prompt.
2. `life_event_query_service.list_life_events_for_day(local_date)` is called once.
3. The returned `LifeEventView` list is passed unchanged to both:
   - `action_plan_context_service.build_ai_context(..., events=events)`
   - `planning_constraints_service.build_planning_constraints(events, ...)`
4. The typed report is converted to a compact prompt payload and embedded in the same bounded JSON state.
5. The LLM generates a draft. Existing schema validation and `source="ai"` / `source="template"` behavior remain unchanged.

If constraint analysis fails, the Action Plan context is still built from the already-loaded event list and `planning_constraints_available=false` is sent. If the combined payload cannot fit the budget, the generator retries without constraint details before falling back to the existing Today-only context. If the LifeEvent query fails, both derived contexts are explicitly marked unavailable.

## 3. Read-only contract

`planning_constraints_service` is a pure projection service:

- accepts `LifeEventView` instances and explicit time/scope parameters;
- performs no database access or network calls;
- does not mutate the input event list or its models;
- returns `PlanningConstraintReport`;
- keeps native statuses, priorities, and source identifiers rather than normalizing unrelated domain semantics into invented values.

## 4. Constraint rules

### 4.1 Availability

The current draft request schema has no structured availability-window field. Therefore availability is always `unknown` in C-04.1. A gap between scheduled events is not proof that the user is free. The prompt must ask for confirmation rather than infer available time.

### 4.2 Schedule

- Only `pending` schedule events are considered active scheduling constraints.
- Events are selected by the existing LifeEvent query's local-day overlap scope.
- Events with both start and end timestamps have a computable duration.
- Events with no end timestamp are retained as `unknown_duration`; no end time is invented.
- Positive overlap between known pending intervals creates a `ScheduleConflict`.
- Completed and cancelled schedules do not block future planning.
- Conflict detail is capped in the prompt payload; total conflict count remains and `truncated=true` records partial detail.

### 4.3 Deadlines

- The LifeEvent query includes pending deadlines that are overdue or due before the end-exclusive boundary of the next seven local calendar days.
- Overdue is computed with `due_at < now`, consistent with the existing temporal classification.
- Priority remains the native integer value (0–5); it is not mapped to Action Step's low/medium/high vocabulary.
- A returned parent with a returned pending child is classified as `milestone`; a child with `parent_id` is `subtask`.
- A top-level deadline with no returned pending child is `top_level_unclassified`, not assumed to be a standalone item. Completed or out-of-window children may not be in the selected projection.
- The compact AI payload includes confirmed `parent_id`/`child_id` pairs from the selected projection so the model can avoid double-counting a known milestone and its returned subtasks.
- Deadline effort estimates are unavailable in the current deadline contract. The service does not invent them.

### 4.4 Active work and Pomodoro

- `active` Action Steps are surfaced with their current estimate, confirmed effort, recorded actual seconds, Pomodoro count, interruption count, and materialization IDs.
- Running Pomodoro sessions are surfaced with pause state and resolved focus target when available.
- Active work is sorted deterministically, preferring the earliest known start time.

### 4.5 Habits and coverage

- Active habit definitions and current-day logs are counted as selected data.
- No future habit occurrences are generated because the current projection does not provide a sufficient recurrence rule.
- Coverage explicitly records the schedule local-day window and deadline end-exclusive local date. It does not claim to cover all future schedules or all deadlines.

## 5. Prompt payload and budget

The full typed report remains available to deterministic callers and tests. `to_ai_payload()` emits a compact summary because the existing Action Plan context budget is 2,000 characters.

The payload includes:

- availability status;
- schedule counts, unknown-duration IDs, and capped conflict details;
- deadline counts, overdue count, milestone/subtask counts, confirmed parent-child ID pairs, and unknown hierarchy count;
- active-step IDs and running Pomodoro state;
- unknown/warning codes and counts;
- explicit data-coverage boundaries;
- `truncated` and per-list `omitted_items` metadata.

The serializer first removes lower-priority Today context items and optional plan details, then trims repetitive constraint details. It preserves aggregate counts and sets `truncated=true` whenever constraint detail is omitted. It never turns an incomplete list into a claim that no conflict exists.

## 6. Failure behavior

| Failure | Behavior |
|---|---|
| Today context unavailable | Existing minimal context fallback; both derived context flags false |
| LifeEvent query unavailable | Existing Today-only fallback; both derived context flags false |
| Constraint analysis unavailable | Keep Action Plan projection; set `planning_constraints_available=false` |
| Combined constraint payload exceeds budget | Retry with Action Plan projection but no constraint detail; set availability false |
| Action Plan context still cannot fit | Existing bounded Today-only fallback |
| LLM/provider or JSON validation failure | Existing explicit template fallback with `source="template"` |

## 7. Files

- `backend/app/schemas/planning_constraints.py` — typed report contracts.
- `backend/app/services/planning_constraints_service.py` — pure deterministic analysis and compact AI projection.
- `backend/app/services/action_plan_context_service.py` — shared event injection and constraint-aware budget trimming.
- `backend/app/services/action_plan_ai_service.py` — one LifeEvent query shared by both builders and explicit fallback behavior.
- `backend/app/prompts/action_plan.md` — constraint interpretation rules.
- `backend/tests/unit/test_planning_constraints_service.py` — pure unit coverage.
- `backend/tests/service/test_action_plan_constraints_integration.py` — shared-query, prompt payload, failure, and budget integration coverage.

## 8. Acceptance

The patch adds tests for:

- unknown availability;
- schedule overlap and open-ended schedule duration;
- completed/cancelled schedule exclusion;
- deadline overdue state and partial parent-child classification;
- active steps and paused running Pomodoro;
- no future habit occurrence inference;
- DST-aware local-day boundaries;
- input immutability;
- bounded conflict details and explicit truncation;
- one LifeEvent query shared by both context builders;
- constraint-analysis failure preserving Action Plan context;
- query failure marking both derived contexts unavailable;
- oversized constraint payload falling back without discarding Action Plan context.

The patch authoring environment can run the pure service and isolated integration tests. Final verification must be run in the user's actual project environment, followed by the complete backend test suite.
