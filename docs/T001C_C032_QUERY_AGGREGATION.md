# T-001C C-03.2 — 统一生活事件只读查询聚合层

## 1. 目标与边界

新增 `app.services.life_event_query_service.list_life_events_for_day()`，在一个 SQLite 只读快照中读取现有八类领域数据，并复用 C-03.1 的纯适配器输出 `list[LifeEventView]`。

本阶段只新增查询服务，不替换旧 CRUD API，不修改 `/context/today` 的响应结构，不改前端，不修改业务 Service，不新增数据库表或迁移。

## 2. 数据来源与选择范围

| 领域 | 查询范围 | 依据/说明 |
|---|---|---|
| `schedule_event` | 与指定本地日历日有时间重叠的日程；保留 pending/completed/cancelled | 与 `list_schedule_for_date()` 相同的区间条件 |
| `deadline` | `pending` 且 `due_at` 早于指定日期之后第 8 个本地日的起点；包含逾期及未来 7 天 | 与 `context_service._deadline_context()` 相同 |
| `habit` | `active = 1` 的习惯定义 | 与 `list_habits_today()` 相同 |
| `habit_log` | `local_date` 等于指定本地日期的记录 | 记录是独立执行事实；即使习惯已归档，也保留当天已有记录 |
| `action_plan` | 状态不是 `completed` 或 `cancelled` 的计划（draft/confirmed/adjusted/active） | 为行动搭档提供当前非终结计划上下文 |
| `action_step` | 属于非终结计划的全部可执行步骤 | 保留 pending/active/completed/skipped 原生状态 |
| `pomodoro_session` | `started_at` 落在指定本地日历日内的会话，包含 completed/cancelled/running | 与 `list_pomodoros_for_range()` 相同 |
| `timeline_event` | 与指定本地日历日有时间重叠的时间轴记录 | 与 `list_timeline_for_date()` 相同 |

`local_date` 默认取 `APP_TIMEZONE` 下的今天；传入时必须是规范 `YYYY-MM-DD`。`now` 可注入，必须是带时区的 `datetime`，用于统一计算 DDL/日程的时间状态。

## 3. 关联解析

所有关联在聚合层批量解析，适配器不执行 I/O：

- deadline.parent_id → deadline
- habit_log.habit_id → habit
- action_step.plan_id → action_plan
- action_step.deadline_id / schedule_id → deadline / schedule_event
- pomodoro_session.action_step_id / deadline_id / schedule_event_id → 对应目标
- timeline_event(source_type='pomodoro').source_id → pomodoro_session

目标可能不在当前日期的主查询结果中，因此关联解析按引用 ID 直接批量读取目标标题。时间轴引用的番茄会话即使开始于其他日期，也会额外批量读取以判断关系是否存在。

查不到的目标不伪造标题或关系；适配器保留原始引用 ID，并写入 `missing_relations`。非 `pomodoro` 的多态时间轴来源继续由适配器标记为 `unresolved_relations`。

## 4. 一致性、只读与排序

1. 每次查询只调用一次 `get_connection()`。
2. 设置连接级 `PRAGMA query_only = ON`，随后执行 `BEGIN`，所有领域查询与关联查询读取同一个 SQLite 快照。
3. 不执行 INSERT/UPDATE/DELETE，不调用领域写入 Service。
4. 连接关闭时结束只读事务。
5. 结果稳定排序：`start_at` → `due_at` → `local_date` 对应的本地日开始时刻 → `created_at`/`updated_at`；相同时间按 `(ref.kind, ref.id)` 排序。
6. 关联 ID 采用批量 `IN` 查询，每批最多 500 个 ID，避免逐行 N+1 查询。

本阶段没有公开 API、分页参数或写入能力；该函数是供后续 Today/行动搭档读取接入的内部投影服务。

## 5. 与旧 Today 数据的兼容边界

旧 `/context/today` 和旧页面数据流保持原样。新投影与旧查询逐项核对了日程、DDL、活跃习惯、当日番茄和时间轴的记录 ID 选择范围。

`LifeEventView` 不替代旧习惯卡片的 `met/progress` 派生值，也不在纯适配器中重新计算运行中番茄的动态耗时。因此本阶段不把旧 Today 响应切换为统一事件列表；后续接入时必须保留这些旧视图字段或明确新的展示投影契约。

## 6. 测试覆盖

新增 `backend/tests/service/test_life_event_query_service.py`，覆盖：

- 八种实体均可投影，跨表相同整数 ID 不混淆；
- 关联解析与目标标题；
- 缺失/已删除目标保留引用 ID 并记录 `missing_relations`；
- 时间轴关联到当前日期范围之外的番茄会话；
- 跨日重叠、边界时刻、APP_TIMEZONE 日期范围；
- 取消日程、完成/取消计划、归档习惯及当日记录的选择语义；
- 与旧 Today 查询范围逐项对照；
- 单连接、query_only、只读 SQL、固定数量级查询；
- 非法日期与无时区 `now` 拒绝。

不新增迁移，不改变现有 API 和领域状态机。
