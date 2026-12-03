# T-001C C-03.3A — Action Plan AI Context Budgeting

## Scope

This slice adds read-only executable action-plan context to AI draft generation.
It does not change database schema, action-plan CRUD, step state transitions,
`/context/today`, or any write-side domain service.

## Data source and projection

- Existing `context_service.get_today_context()` remains the source for the
  current Today payload: schedule, deadlines, habits, Pomodoro summary and
  timeline.
- `life_event_query_service.list_life_events_for_day(local_date)` is reused as
  the read-only source for active/non-terminal action plans and executable
  steps. It owns the single-snapshot LifeEvent query and relation resolution.
- `action_plan_context_service` groups `action_plan` and `action_step` views
  using the `belongs_to` relation. It does not read `steps_json` as executable
  work; original draft titles remain separate from `action_plan_steps`.
- The projection includes only bounded, relevant fields. It does not expose
  arbitrary database columns or call a write operation.

## Budget policy

The serialized state supplied to the action-plan prompt is compact JSON and is
limited to 2,000 Python characters. It is never sliced mid-JSON.

Executable steps are selected in this order:

1. `active` steps first;
2. among active steps, the earliest `started_at` first;
3. stable tie-breakers: plan ID, position, step ID;
4. `pending`, then `completed`, then `skipped` steps.

Selection is a strict priority prefix: once the next higher-priority step cannot
fit, lower-priority steps are not added. Within each plan, retained steps are
serialized in `(position, id)` ascending order.

The payload reports omissions in `omitted.executable_steps`. If space is needed,
low-priority Today collection entries are removed from the end of their
existing query order; removed entries are counted in `omitted.context_items`.
Optional plan detail fields may be omitted and are counted in
`omitted.plan_details`. The input context, source events and projected plan
records are not mutated.

`action_plans_available` distinguishes a successful query returning no plans
from a query failure. On a query failure, draft generation continues using the
existing Today context and marks the unified action-plan data unavailable.

## Integration

`action_plan_ai_service.generate_draft()` now obtains a structured JSON string
from `action_plan_context_service.build_ai_context()` and inserts it directly
into the prompt. The previous `state[:2000]` character slicing is removed.
The existing AI response validation and `source="template"` fallback remain
unchanged.

## Tests added

`backend/tests/service/test_action_plan_context_service.py` covers:

- late-position active step retention under a constrained budget;
- omitted-step accounting, valid JSON, 2,000-character bound and stable step
  ordering;
- oldest-active-first selection across multiple active plans;
- grouping by `belongs_to` and `(position, id)` ordering;
- use of the unified query service for the requested local date;
- `generate_draft()` integration without character slicing;
- explicit unavailable marker when the unified action-plan query fails.

## Validation limitation

The supplied source archive contains the selected source files, not the complete
backend project, database fixture setup, prompt assets or full dependency set.
The focused tests were therefore executed in a source-only harness with minimal
stubs for omitted infrastructure. The full project test suite must be run after
applying this patch to the local repository.
