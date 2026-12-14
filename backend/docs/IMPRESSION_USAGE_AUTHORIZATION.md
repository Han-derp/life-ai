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

Planning and companionship consumers must use:

- `memory_service.list_authorized_impressions("planning")`
- `memory_service.list_authorized_impressions("companionship")`

Do not read all impressions and reimplement permission checks in each consumer.
This P1 patch provides the gate; it does not yet wire P2 prompt assembly to it.
