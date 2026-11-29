"""Synthetic rows only; no domain services are used by the adapter."""
from copy import deepcopy
from datetime import date, datetime, timezone
import ast
import inspect

import pytest
from app.services import life_event_adapter as a
from app.schemas.life_event import LifeEventView

NOW = datetime(2026, 11, 28, 4, tzinfo=timezone.utc)
STAMP = '2026-11-28T12:00:00+08:00'
BASE = dict(id=1, title='test', created_at=STAMP, updated_at=STAMP)
CASES = [
    (a.adapt_schedule_event, dict(completion_status='pending', start_at=STAMP), dict(now=NOW), 'schedule_event', 'open'),
    (a.adapt_deadline, dict(completion_status='pending', due_at=STAMP), dict(now=NOW), 'deadline', 'open'),
    (a.adapt_habit, dict(name='habit', active=1), {}, 'habit', 'open'),
    (a.adapt_habit_log, dict(habit_id=2, local_date='2026-11-28'), {}, 'habit_log', 'recorded'),
    (a.adapt_action_plan, dict(status='draft'), {}, 'action_plan', 'open'),
    (a.adapt_action_step, dict(status='pending', plan_id=2), {}, 'action_step', 'open'),
    (a.adapt_pomodoro_session, dict(status='running', started_at=STAMP, custom_label='reading'), {}, 'pomodoro_session', 'in_progress'),
    (a.adapt_timeline_event, dict(start_at=STAMP, source_type='manual'), {}, 'timeline_event', 'recorded'),
]

@pytest.mark.parametrize('fn,extra,kwargs,kind,category', CASES)
def test_basic_mapping_and_no_mutation(fn, extra, kwargs, kind, category):
    row = BASE | extra
    before = deepcopy(row)
    result = fn(row, **kwargs)
    assert isinstance(result, LifeEventView)
    assert result.ref.kind == kind and result.ref.id == 1
    assert result.lifecycle.category == category
    assert result.created_at == NOW and result.updated_at == NOW
    assert row == before
    LifeEventView.model_validate_json(result.model_dump_json())

STATUS_CASES = []
for fn, extra, kwargs, kind, _ in CASES:
    states = ({'pending':'open','completed':'completed','cancelled':'cancelled'} if kind in ('schedule_event','deadline') else
              {'draft':'open','confirmed':'open','adjusted':'open','active':'in_progress','completed':'completed','cancelled':'cancelled'} if kind=='action_plan' else
              {'pending':'open','active':'in_progress','completed':'completed','skipped':'skipped'} if kind=='action_step' else
              {'running':'in_progress','completed':'completed','cancelled':'cancelled'} if kind=='pomodoro_session' else {})
    field = 'completion_status' if kind in ('schedule_event','deadline') else 'status'
    for native, category in states.items():
        STATUS_CASES.append((fn, BASE | extra | {field:native}, kwargs, native, category))

@pytest.mark.parametrize('fn,row,kwargs,native,category', STATUS_CASES)
def test_all_native_statuses(fn,row,kwargs,native,category):
    life = fn(row,**kwargs).lifecycle
    assert (life.native_status,life.category)==(native,category)

@pytest.mark.parametrize('fn,extra,kwargs,kind,category', CASES)
def test_naive_audit_timestamp_rejected(fn,extra,kwargs,kind,category):
    with pytest.raises(ValueError):
        fn(BASE | extra | {'created_at':'2026-11-28T12:00:00'},**kwargs)

@pytest.mark.parametrize('fn,row,kwargs,native,category', STATUS_CASES)
def test_unknown_status_rejected(fn,row,kwargs,native,category):
    field = 'completion_status' if 'completion_status' in row else 'status'
    with pytest.raises(ValueError):
        fn(row | {field:'unknown'},**kwargs)

@pytest.mark.parametrize('active,category,native',[(0,'archived','archived'),(1,'open','active')])
def test_habit_archive(active,category,native):
    v=a.adapt_habit(BASE | dict(name='h',active=active))
    assert (v.lifecycle.category,v.lifecycle.native_status)==(category,native)
    assert v.attributes.details['active']==active

@pytest.mark.parametrize('bad',[2,'0',None])
def test_bad_habit_state(bad):
    with pytest.raises(ValueError): a.adapt_habit(BASE | dict(name='h',active=bad))

@pytest.mark.parametrize('start,end,expected',[
    ('2026-11-28T05:00Z',None,'upcoming'),
    ('2026-11-28T03:00Z','2026-11-28T04:00Z','ongoing'),
    ('2026-11-28T03:00Z',None,'overdue'),
])
def test_schedule_temporal_boundaries(start,end,expected):
    v=a.adapt_schedule_event(BASE | dict(completion_status='pending',start_at=start,end_at=end),now=NOW)
    assert v.lifecycle.temporal_status==expected

@pytest.mark.parametrize('value',['bad','2026-11-28T12:00:00',12])
def test_invalid_absolute_time(value):
    with pytest.raises(ValueError): a.adapt_deadline(BASE | dict(completion_status='pending',due_at=value),now=NOW)


def test_timezone_and_calendar_date():
    v=a.adapt_deadline(BASE | dict(completion_status='pending',due_at='2026-11-28T00:30+08:00'),now=NOW)
    assert v.temporal.due_at.isoformat()=='2026-11-27T16:30:00+00:00'
    log=a.adapt_habit_log(BASE | dict(local_date='2026-11-28',habit_id=2))
    assert log.temporal.local_date==date(2026,11,28)
    with pytest.raises(ValueError): a.adapt_habit_log(BASE | dict(local_date=NOW,habit_id=2))


def test_multiple_relations_and_separate_marks():
    row=BASE | dict(status='pending',plan_id=2,deadline_id=3,importance=3,difficulty=0,priority='low')
    related={('action_plan',2):'p',('deadline',3):'d',('schedule_event',4):'s'}
    v=a.adapt_action_step(row,related=related)
    assert [r.relation_type for r in v.relations]==['belongs_to','materialized_as']
    assert [r.target.id for r in v.relations]==[2,3]
    assert (v.attributes.importance,v.attributes.difficulty,v.attributes.priority)==(3,0,'low')

@pytest.mark.parametrize('related,bucket',[(None,'unresolved_relations'),({},'missing_relations')])
def test_missing_targets_preserve_ids(related,bucket):
    v=a.adapt_action_step(BASE | dict(status='pending',plan_id=999,deadline_id=None),related=related)
    assert v.relations==[] and v.attributes.details['plan_id']==999
    assert v.attributes.details[bucket]==['plan_id:action_plan:999']


def test_all_relation_types_and_titles():
    d=a.adapt_deadline(BASE | dict(completion_status='pending',due_at=STAMP,parent_id=9),now=NOW,related={('deadline',9):'parent'})
    assert d.relations[0].relation_type=='child_of'
    h=a.adapt_habit_log(BASE | dict(local_date='2026-11-28',habit_id=9),related={('habit',9):'reading'})
    assert h.title=='reading' and h.relations[0].relation_type=='instance_of'
    t=a.adapt_pomodoro_session(BASE | dict(status='running',started_at=STAMP,action_step_id=9),related={('action_step',9):'step',('deadline',8):'ddl'})
    assert t.title=='step' and len(t.relations)==1
    assert all(r.relation_type=='focuses_on' for r in t.relations)
    e=a.adapt_timeline_event(BASE | dict(start_at=STAMP,source_type='pomodoro',source_id=9),related={('pomodoro_session',9):'timer'})
    assert e.relations[0].relation_type=='derived_from'

@pytest.mark.parametrize('status,paused',[('running',True),('completed',False),('cancelled',False)])
def test_pause_is_not_lifecycle(status,paused):
    v=a.adapt_pomodoro_session(BASE | dict(status=status,started_at=STAMP,paused_at=STAMP,custom_label='reading'))
    assert v.lifecycle.is_paused is paused
    assert v.attributes.details['paused_at'].endswith('+00:00')

@pytest.mark.parametrize('bad',['{}','[["nested"]]','[1]','null','bad json'])
def test_invalid_plan_details_rejected(bad):
    with pytest.raises(ValueError): a.adapt_action_plan(BASE | dict(status='draft',assumptions_json=bad))


def test_details_lists_and_nested_object_rejection():
    v=a.adapt_action_plan(BASE | dict(status='adjusted',assumptions_json='["a"]',needs_confirmation_json='["b"]'))
    assert v.attributes.details['assumptions']==['a']
    assert v.attributes.details['needs_confirmation']==['b']
    with pytest.raises(ValueError): a.adapt_action_step(BASE | dict(status='pending',plan_id=2,skip_reason={'nested':'bad'}))


def test_invalid_ref_and_reversed_interval():
    with pytest.raises(ValueError): a.adapt_action_step(BASE | dict(status='pending',plan_id=0))
    with pytest.raises(ValueError): a.adapt_timeline_event(BASE | dict(start_at=STAMP,end_at='2026-11-27T00:00Z'))


def test_pure_import_boundary():
    tree=ast.parse(inspect.getsource(a))
    imports=[n.module for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)]
    assert not any(x and (x.startswith('app.services') or x.startswith('app.database')) for x in imports)


def test_adjusted_remains_open():
    life = a.adapt_action_plan(BASE | dict(status='adjusted')).lifecycle
    assert (life.category, life.native_status) == ('open', 'adjusted')


@pytest.mark.parametrize('field,kind', [
    ('schedule_event_id', 'schedule_event'), ('deadline_id', 'deadline'),
    ('action_step_id', 'action_step'), ('custom_label', None),
])
def test_four_valid_pomodoro_targets(field, kind):
    row = BASE | dict(status='running', started_at=STAMP)
    row[field] = 9 if kind else ' 阅读 '
    before = deepcopy(row)
    view = a.adapt_pomodoro_session(row, related={(kind, 9): 'target'} if kind else {})
    assert row == before
    assert view.title == ('target' if kind else ' 阅读 ')
    assert [(r.relation_type, r.target.kind, r.target.id) for r in view.relations] == (
        [('focuses_on', kind, 9)] if kind else [])


@pytest.mark.parametrize('label', [None, '', '   ', '\t\n'])
def test_pomodoro_no_target(label):
    with pytest.raises(ValueError, match='exactly one target'):
        a.adapt_pomodoro_session(BASE | dict(status='running', started_at=STAMP, custom_label=label))


@pytest.mark.parametrize('mask', [m for m in range(16) if m.bit_count() > 1])
def test_pomodoro_multiple_targets(mask):
    targets = [('schedule_event_id', 2), ('deadline_id', 3), ('action_step_id', 4), ('custom_label', 'read')]
    row = BASE | dict(status='running', started_at=STAMP)
    row.update({key: value for bit, (key, value) in enumerate(targets) if mask & (1 << bit)})
    with pytest.raises(ValueError, match='exactly one target'):
        a.adapt_pomodoro_session(row)


def test_whitespace_label_and_missing_target():
    view = a.adapt_pomodoro_session(
        BASE | dict(status='running', started_at=STAMP, deadline_id=9, custom_label='  '), related={})
    assert view.title == '专注（关联目标不可用）'
    assert view.relations == []
    assert view.attributes.details['deadline_id'] == 9
    assert view.attributes.details['missing_relations'] == ['deadline_id:deadline:9']


@pytest.mark.parametrize('fn,extra,field', [
    (a.adapt_action_step, {'status': 'pending'}, 'plan_id'),
    (a.adapt_habit_log, {'local_date': '2026-11-28'}, 'habit_id'),
])
@pytest.mark.parametrize('case', ['missing', None, 0, -1, True, '2', 2.5])
def test_required_reference(fn, extra, field, case):
    row = BASE | extra
    if case != 'missing':
        row[field] = case
    with pytest.raises(ValueError, match='positive integer'):
        fn(row, related={})


def test_double_materialization_rejected():
    with pytest.raises(ValueError, match='both deadline and schedule'):
        a.adapt_action_step(BASE | dict(status='pending', plan_id=2, deadline_id=3, schedule_id=4))


@pytest.mark.parametrize('field,kind', [('deadline_id', 'deadline'), ('schedule_id', 'schedule_event')])
def test_single_materialization(field, kind):
    view = a.adapt_action_step(
        BASE | dict(status='pending', plan_id=2) | {field: 3},
        related={('action_plan', 2): 'plan', (kind, 3): 'target'})
    assert [(r.relation_type, r.target.kind) for r in view.relations] == [
        ('belongs_to', 'action_plan'), ('materialized_as', kind)]


def test_missing_habit_reference():
    view = a.adapt_habit_log(BASE | dict(local_date='2026-11-28', habit_id=99), related={})
    assert view.relations == []
    assert view.attributes.details['habit_id'] == 99
    assert view.attributes.details['missing_relations'] == ['habit_id:habit:99']


def test_draft_titles_separate_from_executable_steps():
    row = BASE | dict(
        status='confirmed',
        steps_json='[{"title":"draft A","minutes":25},{"title":"draft B","minutes":10}]',
        executable_steps=[{'title': 'changed executable title'}])
    before = deepcopy(row)
    view = a.adapt_action_plan(row)
    assert view.attributes.details['draft_step_titles'] == ['draft A', 'draft B']
    assert 'executable_steps' not in view.attributes.details
    assert row == before
    LifeEventView.model_validate_json(view.model_dump_json())


@pytest.mark.parametrize('bad', ['bad JSON', '{}', 'null', '[null]', '["title"]', '[{}]',
                                 '[{"title":1}]', '[{"title":{}}]', '[{"title":""}]',
                                 '[{"title":"   "}]', None, []])
def test_invalid_draft_steps(bad):
    with pytest.raises(ValueError):
        a.adapt_action_plan(BASE | dict(status='draft', steps_json=bad))


def test_empty_and_absent_draft_steps():
    assert a.adapt_action_plan(BASE | dict(status='draft', steps_json='[]')).attributes.details['draft_step_titles'] == []
    assert 'draft_step_titles' not in a.adapt_action_plan(BASE | dict(status='draft')).attributes.details


@pytest.mark.parametrize('field', ['schedule_event_id', 'deadline_id', 'action_step_id'])
@pytest.mark.parametrize('bad', [0, -1, True, '2'])
def test_invalid_pomodoro_entity_id(field, bad):
    with pytest.raises(ValueError, match='positive integer'):
        a.adapt_pomodoro_session(BASE | dict(status='running', started_at=STAMP) | {field: bad})


@pytest.mark.parametrize('bad', [12, {}, 'x' * 201])
def test_invalid_custom_label(bad):
    with pytest.raises(ValueError, match='custom_label'):
        a.adapt_pomodoro_session(BASE | dict(status='running', started_at=STAMP, custom_label=bad))
