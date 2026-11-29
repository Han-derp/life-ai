"""Pure raw-row projections. No I/O, lookups, business commands or clock reads.

Pass ``now`` for schedule/deadline time classification. ``related`` is a caller-
resolved mapping of (kind, id) to title. Only resolved targets become relations;
missing targets retain their original IDs and appear in missing_relations.
None means resolution was not supplied (unresolved_relations), not deletion.
Input rows may be dicts or sqlite3.Row; neither inputs nor related are mutated.
"""
from collections.abc import Mapping
from datetime import date, datetime, timezone
import json

from app.core.time_utils import parse_utc
from app.schemas.life_event import (
    EntityRef, EntityRelation, EventAttributes, EventLifecycle, EventTemporal,
    LifeEventView,
)

_DONE = {'pending': 'open', 'completed': 'completed', 'cancelled': 'cancelled'}
_PLAN = {'draft': 'open', 'confirmed': 'open', 'adjusted': 'open',
         'active': 'in_progress', 'completed': 'completed', 'cancelled': 'cancelled'}
_STEP = {'pending': 'open', 'active': 'in_progress', 'completed': 'completed', 'skipped': 'skipped'}
_TIMER = {'running': 'in_progress', 'completed': 'completed', 'cancelled': 'cancelled'}


def _time(value):
    if value is None:
        return None
    if isinstance(value, str):
        return parse_utc(value)
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    raise ValueError('absolute time must be an aware datetime or ISO timestamp')


def _id(value):
    if type(value) is not int or value <= 0:
        raise ValueError('reference ID must be a positive integer')
    return value


def _status(row, field, states):
    value = row[field]
    if not isinstance(value, str) or value not in states:
        raise ValueError(f'unknown {field}: {value!r}')
    return EventLifecycle(category=states[value], native_status=value)


def _details(row, names):
    # Explicit allowlist: never forward arbitrary row fields or nested objects.
    result = {key: row[key] for key in names.split() if key in row}
    EventAttributes(details=result)  # validate before further processing
    return result


def _relations(row, specs, related, details):
    result = []
    for field, kind, relation in specs:
        value = row.get(field)
        details[field] = value
        if value is None:
            continue
        ref = EntityRef(kind=kind, id=_id(value))
        key = (kind, value)
        if related is None or key not in related:
            bucket = 'unresolved_relations' if related is None else 'missing_relations'
            details.setdefault(bucket, []).append(f'{field}:{kind}:{value}')
        else:
            result.append(EntityRelation(relation_type=relation, target=ref))
    return result


def _view(row, kind, title, lifecycle, temporal=None, details=None, relations=()):
    return LifeEventView(
        ref=EntityRef(kind=kind, id=_id(row['id'])), title=title,
        description=row.get('description'), lifecycle=lifecycle,
        temporal=temporal or EventTemporal(),
        attributes=EventAttributes(
            importance=row.get('importance'), difficulty=row.get('difficulty'),
            priority=row.get('priority'), source_type=row.get('source_type'),
            note=row.get('note'), details=details or {}),
        relations=list(relations), created_at=_time(row.get('created_at')),
        updated_at=_time(row.get('updated_at')),
    )


def adapt_schedule_event(row, *, now: datetime) -> LifeEventView:
    row = dict(row)
    life = _status(row, 'completion_status', _DONE)
    temporal = EventTemporal(start_at=_time(row['start_at']), end_at=_time(row.get('end_at')))
    if temporal.start_at is None or now is None:
        raise ValueError('start_at and now are required')
    moment = _time(now)
    life.temporal_status = (life.native_status if life.category != 'open' else
                           'upcoming' if moment < temporal.start_at else
                           'ongoing' if temporal.end_at is not None and moment <= temporal.end_at else 'overdue')
    return _view(row, 'schedule_event', row['title'], life, temporal)


def adapt_deadline(row, *, now: datetime, related: Mapping | None = None) -> LifeEventView:
    row = dict(row)
    life = _status(row, 'completion_status', _DONE)
    temporal = EventTemporal(due_at=_time(row['due_at']))
    if temporal.due_at is None or now is None:
        raise ValueError('due_at and now are required')
    moment = _time(now)
    life.temporal_status = (life.native_status if life.category != 'open' else
                           'overdue' if temporal.due_at < moment else 'upcoming')
    details = _details(row, 'sort_order')
    rel = _relations(row, [('parent_id', 'deadline', 'child_of')], related, details)
    return _view(row, 'deadline', row['title'], life, temporal, details, rel)


def adapt_habit(row) -> LifeEventView:
    row = dict(row)
    active = row['active']
    if type(active) not in (int, bool) or active not in (0, 1):
        raise ValueError('active must be 0 or 1')
    details = _details(row, 'active tracking_type aggregation_mode unit target_value target_text target_operator time_anchor_minute')
    life = EventLifecycle(category='open' if active else 'archived', native_status='active' if active else 'archived')
    return _view(row, 'habit', row['name'], life, details=details)


def adapt_habit_log(row, *, related: Mapping | None = None) -> LifeEventView:
    row = dict(row)
    _id(row.get('habit_id'))
    day = row['local_date']
    if isinstance(day, str):
        day = date.fromisoformat(day)
    if type(day) is not date:
        raise ValueError('local_date must be a calendar date, not a timestamp')
    details = _details(row, 'value_bool value_number value_text')
    rel = _relations(row, [('habit_id', 'habit', 'instance_of')], related, details)
    title = (related or {}).get(('habit', row.get('habit_id')), '习惯记录（关联习惯不可用）')
    return _view(row, 'habit_log', title, EventLifecycle(category='recorded'),
                 EventTemporal(local_date=day), details, rel)


def adapt_action_plan(row) -> LifeEventView:
    row = dict(row)
    details = _details(row, 'blocking_type minimum_plan fallback_plan')
    for field in ('assumptions', 'needs_confirmation'):
        value = json.loads(row[field + '_json']) if field + '_json' in row else row.get(field, [])
        if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
            raise ValueError(f'{field} must be a list of strings')
        details[field] = list(value)
    if 'steps_json' in row:
        raw_steps = row['steps_json']
        if not isinstance(raw_steps, str):
            raise ValueError('steps_json must be a JSON string')
        steps = json.loads(raw_steps)
        if not isinstance(steps, list) or any(
            not isinstance(step, dict) or not isinstance(step.get('title'), str)
            or not step['title'].strip() for step in steps
        ):
            raise ValueError('steps_json must contain draft step objects with nonempty titles')
        # Original draft only: executable_steps are a separate source of truth.
        details['draft_step_titles'] = [step['title'] for step in steps]
    row['description'] = row.get('reason')
    return _view(row, 'action_plan', row['title'], _status(row, 'status', _PLAN), details=details)


def adapt_action_step(row, *, related: Mapping | None = None) -> LifeEventView:
    row = dict(row)
    _id(row.get('plan_id'))
    if row.get('deadline_id') is not None and row.get('schedule_id') is not None:
        raise ValueError('action_step cannot materialize as both deadline and schedule')
    details = _details(row, 'minutes estimated_minutes confirmed_minutes actual_minutes actual_seconds pomodoro_count interruption_count skip_reason position')
    rel = _relations(row, [('plan_id', 'action_plan', 'belongs_to'),
                           ('deadline_id', 'deadline', 'materialized_as'),
                           ('schedule_id', 'schedule_event', 'materialized_as')], related, details)
    return _view(row, 'action_step', row['title'], _status(row, 'status', _STEP),
                 EventTemporal(start_at=_time(row.get('started_at')), end_at=_time(row.get('completed_at'))), details, rel)


def adapt_pomodoro_session(row, *, related: Mapping | None = None) -> LifeEventView:
    row = dict(row)
    label = row.get('custom_label')
    if label is not None and (not isinstance(label, str) or len(label) > 200):
        raise ValueError('custom_label must be a string of at most 200 characters')
    has_label = bool(label and label.strip())
    target_count = sum(row.get(field) is not None for field in (
        'schedule_event_id', 'deadline_id', 'action_step_id'))
    # Match PomodoroStart.validate_target without calling a domain service.
    if target_count + has_label != 1:
        raise ValueError('pomodoro_session requires exactly one target')
    life = _status(row, 'status', _TIMER)
    paused = _time(row.get('paused_at'))
    life.is_paused = life.native_status == 'running' and paused is not None
    details = _details(row, 'planned_minutes actual_minutes focus_seconds elapsed_seconds paused_seconds custom_label')
    details['paused_at'] = paused.isoformat() if paused is not None else None
    specs = [('action_step_id', 'action_step', 'focuses_on'),
             ('schedule_event_id', 'schedule_event', 'focuses_on'),
             ('deadline_id', 'deadline', 'focuses_on')]
    rel = _relations(row, specs, related, details)
    title = label if has_label else '专注（关联目标不可用）'
    for field, kind, _ in specs:
        if (kind, row.get(field)) in (related or {}):
            title = related[(kind, row[field])]
            break
    start = _time(row['started_at'])
    if start is None:
        raise ValueError('started_at is required')
    return _view(row, 'pomodoro_session', title, life,
                 EventTemporal(start_at=start, end_at=_time(row.get('ended_at'))), details, rel)


def adapt_timeline_event(row, *, related: Mapping | None = None) -> LifeEventView:
    row = dict(row)
    details = _details(row, 'source_id')
    rel = []
    if row.get('source_type') == 'pomodoro':
        rel = _relations(row, [('source_id', 'pomodoro_session', 'derived_from')], related, details)
    elif row.get('source_id') is not None:
        _id(row['source_id'])
        details['unresolved_relations'] = [f"source_type:{row.get('source_type')}:source_id:{row['source_id']}"]
    start = _time(row['start_at'])
    if start is None:
        raise ValueError('start_at is required')
    return _view(row, 'timeline_event', row['title'], EventLifecycle(category='recorded'),
                 EventTemporal(start_at=start, end_at=_time(row.get('end_at'))), details, rel)
