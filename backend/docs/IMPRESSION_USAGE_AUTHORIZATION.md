# L3 Impression Usage Authorization (P1)

## Purpose

P1 adds explicit, independent permission for using an L3 impression in:

- `planning`
- `companionship`

Agreement with an impression is not authorization. New impressions start with
both purposes set to `not_granted`.

## Permission states

- `not_granted`: no permission record exists; use is denied.
- `granted`: explicit user authorization exists.
- `revoked`: the user or a safety transition withdrew the permission.
- `suspended`: the impression reached the counterexample revision threshold.

Every state transition is recorded in `impression_permission_events`.

## Automatic safety transitions

- When the user disputes an impression, all granted or suspended purposes are
  revoked immediately.
- When counterexamples reach `REVISION_THRESHOLD`, granted purposes are
  suspended. Re-grant is rejected until a new generation is created.
- When an impression is revised, any remaining granted or suspended permission
  on the old generation is revoked. The new generation receives no permission.

No permission is inherited between generations.

## API

Grant or revoke one purpose:

`PUT /api/v1/memory/impressions/{id}/permissions/{purpose}`

Body: `{"authorized": true}` or `{"authorized": false}`.

`purpose` is `planning` or `companionship`.

Read the audit trail:

`GET /api/v1/memory/impressions/{id}/permission-history`

The `ImpressionResponse` also includes `usage_permissions`.

## P2 integration contract

### Implemented in P2

The shared conversational context assembler now uses the `companionship` purpose:

- With a user query, it calls `memory_service.search_authorized_impressions(query, purpose="companionship")`.
- If no eligible, sufficiently confident result is found, it falls back to `memory_service.list_authorized_impressions("companionship")`.
- Authorization, active-generation, dispute, exclusion, and counterexample-threshold filters are applied in the memory service query, before rows are returned to prompt assembly.
- Both ordinary chat and proactive companion messages use the same assembler, so they share the same authorization boundary.

L3 impressions without companionship permission are not injected into conversational prompts. Disputed, revoked, suspended, excluded, superseded, or revision-required impressions remain available to the memory-management/history features where applicable, but are not used in the companion context.

### Explicitly out of scope for this P2

- L2 observations retain their existing `search_memories()` / `list_observations()` context behavior. This P2 does not claim that L2 has purpose-specific authorization.
- The `planning` permission remains available in the API and service layer, but action-plan AI is not wired to consume it in this change.
- No database migration is required for P2.

Do not read all impressions and reimplement permission checks in each consumer. Use the memory-service authorization gate.
