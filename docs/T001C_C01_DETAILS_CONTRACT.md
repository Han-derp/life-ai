# T-001C C-01 — EventAttributes.details 契约修正

## 决策

`EventAttributes.details` 的值类型由 `JsonScalar` 扩展为：

```python
JsonDetailValue = JsonScalar | list[str]
details: dict[str, JsonDetailValue]
```

## 允许的数据

- 标量：`str`、`int`、`float`、`bool`、`None`
- 一层字符串列表：`list[str]`

因此可以完整承载 `action_plan.assumptions` 与 `action_plan.needs_confirmation`，
同时仍然拒绝任意嵌套对象和多层列表。

## 不变项

- 不改变 `LifeEventView` 的字段结构。
- 不改变 `PlanningItem`。
- 不新增数据库迁移、数据库表或 API 路由。
- 不改变业务 Service、业务状态机或持久化数据。
- `details` 仍不得直接透传完整数据库 row 或内部敏感字段。

## 验收

新增测试覆盖：
1. 标量兼容；
2. `list[str]` 可承载；
3. 嵌套对象拒绝；
4. 嵌套列表拒绝；
5. 非字符串列表元素拒绝。

在现有 T-001B 契约测试基础上运行完整测试集。
