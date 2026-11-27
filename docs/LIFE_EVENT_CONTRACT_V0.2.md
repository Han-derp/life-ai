# Life AI — T-001B 统一生活事件契约草案 v0.2

- 基线：`74742c5c8e86ed1afda5a48d39afa96482ba1d3a`
- Schema：v19
- 性质：应用层数据契约草案；不新增数据库表，不替换旧 CRUD API
- 对应代码：`backend/app/schemas/life_event.py`、`backend/app/schemas/planning.py`

## 1. 本阶段决策

采用：**领域实体继续作为业务事实来源；`LifeEventView` 作为跨模块只读投影；`PlanningItem` 作为算法输入。**

两份契约不能混用：

- `LifeEventView` 回答“系统里有哪些相关生活事项，以及它们当前是什么状态”。
- `PlanningItem` 回答“哪些工作可以安排、哪些时间必须避让”。
- 投影不负责写入；任何写操作仍由领域 Service 或后续统一应用用例完成。

## 2. EntityRef

所有跨领域引用使用：

```json
{"kind": "deadline", "id": 123}
```

当前允许的 `kind`：

- `schedule_event`
- `deadline`
- `habit`
- `habit_log`
- `action_plan`
- `action_step`
- `pomodoro_session`
- `timeline_event`

禁止仅传整数 id。不同表的自增 id 会撞号；`kind + id` 才是稳定引用。

## 3. LifeEventView

```json
{
  "ref": {"kind": "deadline", "id": 123},
  "title": "完成算法实验",
  "description": null,
  "temporal": {
    "start_at": null,
    "end_at": null,
    "due_at": "2026-12-04T07:00:00Z",
    "local_date": null
  },
  "lifecycle": {
    "category": "open",
    "native_status": "pending",
    "temporal_status": "upcoming",
    "is_paused": null
  },
  "attributes": {
    "importance": null,
    "difficulty": null,
    "priority": 3,
    "source_type": null,
    "note": null,
    "details": {"sort_order": 0}
  },
  "relations": [],
  "created_at": "2026-11-27T01:00:00Z",
  "updated_at": "2026-11-27T01:00:00Z"
}
```

### 3.1 时间规则

- 所有 `*_at` 输入均须为带时区的 ISO 8601 时间；Schema 会将其规范化为 UTC 后再序列化。
- `local_date` 是 `APP_TIMEZONE` 下的本地日历日期，不应转换成 UTC 午夜时间。
- `start_at` / `end_at` / `due_at` 含义不同，不强制每类实体都填满。
- `end_at` 不早于 `start_at`。
- 旧 API 中的 `*_at_local` 继续保留；本契约不替换旧接口。

### 3.2 状态规则

`lifecycle.category` 只用于跨页面筛选，`native_status` 保留原领域状态，`temporal_status` 表达时间状态。不能用通用分类覆盖领域状态机。

| 来源 | 原生状态/字段 | lifecycle.category | temporal_status / 其他 |
|---|---|---|---|
| schedule_event | pending | open | 使用现有 `time_status` |
| schedule_event | completed | completed | completed |
| schedule_event | cancelled | cancelled | cancelled |
| deadline | pending | open | 使用现有 `time_status` |
| deadline | completed | completed | completed |
| deadline | cancelled | cancelled | cancelled |
| action_plan | draft / confirmed / adjusted | open | 不派生时间状态 |
| action_plan | active | in_progress | 不派生时间状态 |
| action_plan | completed | completed | 不派生时间状态 |
| action_plan | cancelled | cancelled | 不派生时间状态 |
| action_step | pending | open | 不派生时间状态 |
| action_step | active | in_progress | 不派生时间状态 |
| action_step | completed | completed | 不派生时间状态 |
| action_step | skipped | skipped | 不派生时间状态 |
| habit | active=1 | open | active 状态保留在 native_status/details |
| habit | active=0 | archived | archived 状态保留在 native_status/details |
| habit_log | 记录存在 | recorded | `local_date`；`met` 是结果字段，不是状态机 |
| pomodoro_session | running | in_progress | `is_paused` 独立表达暂停 |
| pomodoro_session | completed | completed | 不派生时间状态 |
| pomodoro_session | cancelled | cancelled | 不派生时间状态 |
| timeline_event | 记录存在 | recorded | start/end 表示实际活动时间 |

### 3.3 关系规则

关系方向从当前投影指向目标实体：

- deadline → parent deadline：`child_of`
- action_step → action_plan：`belongs_to`
- action_step → 落地后的 deadline/schedule_event：`materialized_as`
- pomodoro_session → 绑定目标：`focuses_on`
- habit_log → habit：`instance_of`
- timeline_event → 可解析的来源实体：`derived_from`

多态引用只有在来源类型可识别、目标仍存在时才输出关系；不因缺少外键而伪造完整性。已删除或无法解析的目标应保留源记录并报告缺失关联，不得让整个列表失败。

## 4. 字段来源矩阵

| EntityRef.kind | title / description | temporal | lifecycle | attributes / details | relations |
|---|---|---|---|---|---|
| schedule_event | `schedule_events.title/description` | `start_at/end_at` | `completion_status` + `event_time_status()` | `source_type/note` | 暂无强制关系 |
| deadline | `deadlines.title/description` | `due_at` | `completion_status` + `deadline_time_status()` | `priority/sort_order` | `parent_id → child_of` |
| habit | `habits.name` 映射 title | 无 | `active` | tracking_type、aggregation_mode、unit、target_*、time_anchor_minute | 暂无 |
| habit_log | 通过 `habit_id` 读取 habit.name；若 habit 已删除则使用明确的缺失占位 | `local_date` | `recorded` | `value_bool/value_number/value_text/note` 为持久化值；`met/progress` 由 `habit_service._habit_row_to_today()` 根据习惯目标计算 | `habit_id → instance_of` |
| action_plan | `action_plans.title/reason` | 无 | `status` | blocking_type、minimum_plan、fallback_plan、assumptions、needs_confirmation | 步骤反向属于计划，不在计划上重复展开全部关系 |
| action_step | `action_plan_steps.title` | `started_at/completed_at` | `status` | importance、difficulty、priority、minutes、estimated_minutes、confirmed_minutes、actual_seconds、pomodoro_count、interruption_count | `plan_id → belongs_to`；deadline_id/schedule_id → materialized_as |
| pomodoro_session | 绑定目标标题或 custom_label | `started_at/ended_at` | `status` | planned_minutes、actual_minutes、focus_seconds、elapsed_seconds、paused_seconds、`paused_at` 为持久化字段；is_paused 由 `status == 'running' AND paused_at IS NOT NULL` 派生；结束时可能保留非空 `paused_at` | 绑定目标 → focuses_on |
| timeline_event | `timeline_events.title` | `start_at/end_at` | `recorded` | `source_type/note` | 可解析 source_type/source_id → derived_from |

`details` 只装领域专属标量字段，不把整个数据库 row 原样透传，也不把内部敏感字段放进统一上下文。

## 5. PlanningItem V1 草案

第一版仅定义两种可排程输入：

### FlexibleTask

来源只允许 `deadline` 或 `action_step`。

- `estimated_duration_seconds`：当前用于排程的估时。
- `baseline_confirmed_duration_seconds`：确认时冻结的基准估时，仅用于偏差分析，不覆盖当前排程估时。
- `earliest_start_at`：只有数据源或用户明确约束提供时才填写，不推断。
- `deadline_at`：来源为 `deadline` 时必须映射数据库非空字段 `deadlines.due_at`；来源为 `action_step` 时，只有存在明确 DDL 约束才填写。
- `importance` / `difficulty`：仅来自 action_step 当前已有字段；不能从 priority 推导。
- `priority`：保留来源的原始数值或字符串语义。
- `dependencies`：使用 EntityRef，不传裸 id。

估时来源规则：

- action_step 当前估时：`estimated_minutes`，为空时回退 `minutes`，乘 60 转秒。
- action_step 基准估时：`confirmed_minutes * 60`，为空则没有基准样本。
- deadline 当前没有估时字段，故 `estimated_duration_seconds=null`；不虚构默认时长。

### FixedBlock

来源只允许 `schedule_event`。

- `start_at` 必填。
- `end_at` 允许为空，因为现有表允许无结束时间；算法遇到未知时长必须显式标记信息不足，不可猜测结束时间。

### 不作为普通 PlanningItem 的数据

| 来源 | V1 处理 | 原因 |
|---|---|---|
| habit | 暂不生成 HabitOccurrence | 当前没有频率/星期/间隔规则；time_anchor_minute 单独不足以定义发生次数 |
| habit_log | ExecutionEvidence | 是已发生的按日记录，不是待安排工作 |
| pomodoro_session | ExecutionEvidence | 是实际专注证据，用于耗时校准 |
| timeline_event | ExecutionEvidence | 是已发生的活动记录 |
| action_plan | 容器/上下文 | 真正可执行的粒度是 action_step |

## 6. 必须在 T-001E 算法实现前裁决的去重规则

1. **行动步骤已落地为 DDL：** 建议只生成一个 FlexibleTask，以 action_step 为主 ref，把 deadline 作为截止约束/关系，避免同一工作被排两次。
2. **行动步骤已落地为日程：** 建议生成 schedule_event FixedBlock，并关联 action_step；不再为同一 action_step 生成第二个 FlexibleTask。
3. **父 DDL 有子项：** 建议父 DDL 作为里程碑约束，子 DDL 作为实际工作项；但需要明确父子截止时间冲突规则。
4. **无 end_at 的日程：** 保留为固定事件，但标记未知占用时长；规划器不能自行补一个时长。

上述规则是设计建议，不在 T-001B schema 中暗中实现；进入算法实现前须完成决策。

## 7. 当前不做

- 不新增统一数据库表或迁移。
- 不替换现有 CRUD API。
- 不在读取投影中写回状态。
- 不把 priority 转换成 importance/difficulty。
- 不将 habit 定义自动展开成每日任务。
- 不让模型直接写正式日程或执行状态。
- 不在缺乏用户约束和实测数据时假设可用时间、默认时长或最优计划。

## 8. T-001B 验收

- [x] EntityRef 用 kind + id 识别跨表实体。
- [x] LifeEventView 与 PlanningItem 分离。
- [x] 保留 native_status，通用 lifecycle 只用于跨域筛选。
- [x] 统一时间字段要求带时区并规范化为 UTC；本地日期单独表达。
- [x] 通过 Pydantic 契约测试验证正负例和 UTC 规范化。
- [ ] 用户确认第 6 节去重与父 DDL 规则。
- [ ] 在 T-001C 之前完成字段来源矩阵的最终复核。
