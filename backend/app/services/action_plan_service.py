import json

from app.core.exceptions import DomainValidationError, NotFoundError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection
from app.schemas.action_plan import ActionPlanCreate, ActionPlanUpdate
from app.services import action_step_service


def _row(row) -> dict:
    """行 → dict ✓。

    ⚠️ `steps_json` 的解析**兜底** ✗ —— 坏一行坏数据不该让整个列表 500 ✓。
    ⚠️ `blocking_type` 可能是 `NULL` ✓（手工建的计划 / 模型没判断出来 ✓）——
    用 `keys()` 先看一眼 ✓（万一列的迁移没跑到 ✓）。
    """
    try:
        steps = json.loads(row["steps_json"])
    except (TypeError, ValueError):
        steps = []
    if not isinstance(steps, list):
        steps = []

    def _json_list(key: str) -> list:
        if key not in row.keys():
            return []
        try:
            value = json.loads(row[key])
            return value if isinstance(value, list) else []
        except (TypeError, ValueError):
            return []

    return {
        "id": row["id"],
        "title": row["title"],
        "reason": row["reason"],
        "minimum_plan": row["minimum_plan"],
        "fallback_plan": row["fallback_plan"],
        "steps": steps,
        "status": row["status"],
        "blocking_type": row["blocking_type"] if "blocking_type" in row.keys() else None,
        "assumptions": _json_list("assumptions_json"),
        "needs_confirmation": _json_list("needs_confirmation_json"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _with_steps(plan: dict) -> dict:
    """给计划补上**可执行步骤** ✓（`action_plan_steps` 表 ✓）。

    两个字段不一样 ✓，别混 ✗：

    - `plan["steps"]` ✓ = **原始草案**（AI 返回的 JSON ✓，只读 ✓）
    - `plan["executable_steps"]` ✓ = **可执行步骤**（有状态 / 耗时 / 落地链接 ✓）
    """
    if plan is None:
        return plan
    plan["executable_steps"] = action_step_service.list_steps(plan["id"])
    return plan


def create_plan(data: ActionPlanCreate) -> dict:
    """存一份计划 ✓ —— 状态从 `draft` 开始 ✓，**同时物化出可执行步骤** ✓。

    ⚠️ **这里不确认** ✗ —— 确认是用户的动作 ✓（`confirm_plan()` ✓）。
    """
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO action_plans (
                title, reason, minimum_plan, fallback_plan,
                steps_json, status, blocking_type, assumptions_json, needs_confirmation_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)
            """,
            (
                data.title.strip(),
                data.reason,
                data.minimum_plan,
                data.fallback_plan,
                json.dumps(
                    [step.model_dump() for step in data.steps], ensure_ascii=False
                ),
                data.blocking_type,
                json.dumps(data.assumptions, ensure_ascii=False),
                json.dumps(data.needs_confirmation, ensure_ascii=False),
                now,
                now,
            ),
        )
        plan_id = cur.lastrowid
        action_step_service.create_steps_for_plan(conn, plan_id, data.steps, now)

    # ⚠️ **出了 `with` 再读** ✗ —— `list_steps()` 会**开另一个连接** ✓，
    # 在事务里读**看不到还没提交的写入** ✗
    # （2026-10-05：20 条测试全红就是这么来的 ✓）。
    with get_connection() as conn:
        created = conn.execute(
            "SELECT * FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
    return _with_steps(_row(created))


def get_plan(plan_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
    if row is None:
        raise NotFoundError("行动计划不存在。")
    return _with_steps(_row(row))


def list_plans(status: str | None = None) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM action_plans WHERE (? IS NULL OR status = ?) ORDER BY id DESC",
            (status, status),
        ).fetchall()
    return [_with_steps(_row(row)) for row in rows]


def update_plan(plan_id: int, data: ActionPlanUpdate) -> dict:
    """Edit user-facing plan text without rebuilding or resetting execution steps."""
    fields = data.model_dump(exclude_unset=True)
    if not fields:
        return get_plan(plan_id)
    now = to_utc_iso(utc_now())
    assignments = []
    values = []
    for key in ("title", "reason", "minimum_plan", "fallback_plan", "blocking_type"):
        if key in fields:
            value = fields[key]
            if key == "title":
                if value is None or not value.strip():
                    raise DomainValidationError("计划标题不能为空。")
                value = value.strip()
            assignments.append(f"{key} = ?")
            values.append(value)
    for key, column in (("assumptions", "assumptions_json"), ("needs_confirmation", "needs_confirmation_json")):
        if key in fields:
            assignments.append(f"{column} = ?")
            values.append(json.dumps(fields[key] or [], ensure_ascii=False))
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM action_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise NotFoundError("行动计划不存在。")
        assignments.append("updated_at = ?")
        values.extend([now, plan_id])
        conn.execute(
            f"UPDATE action_plans SET {', '.join(assignments)} WHERE id = ?",
            values,
        )
    return get_plan(plan_id)


def delete_plan(plan_id: int) -> dict:
    """只允许删除尚未确认、没有执行或外部关联的草稿。"""
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = conn.execute(
            "SELECT id, status FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise NotFoundError("行动计划不存在。")
        if plan["status"] != "draft":
            raise DomainValidationError(
                "只有尚未确认的草稿可以直接删除；已确认的计划请使用「结束计划」保留记录。"
            )

        steps = conn.execute(
            "SELECT * FROM action_plan_steps WHERE plan_id = ?", (plan_id,)
        ).fetchall()
        if any(
            step["status"] != "pending"
            or step["deadline_id"] is not None
            or step["schedule_id"] is not None
            or step["actual_seconds"] > 0
            or step["pomodoro_count"] > 0
            or step["interruption_count"] > 0
            for step in steps
        ):
            raise DomainValidationError(
                "这份草稿已经有执行或关联记录，不能直接删除；请结束计划以保留记录。"
            )

        running = conn.execute(
            """
            SELECT 1 FROM pomodoro_sessions AS p
            JOIN action_plan_steps AS s ON s.id = p.action_step_id
            WHERE s.plan_id = ? AND p.status = 'running'
            LIMIT 1
            """,
            (plan_id,),
        ).fetchone()
        if running:
            raise DomainValidationError("这份计划关联着正在进行的专注，请先结束专注。")

        conn.execute("DELETE FROM action_plans WHERE id = ?", (plan_id,))
    return {"id": plan_id, "deleted": True}


def delete_step(plan_id: int, step_id: int) -> dict:
    """删除尚未开始、没有执行记录或外部关联的一步，并保持步骤顺序连续。"""
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = conn.execute(
            "SELECT id, status FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise NotFoundError("行动计划不存在。")
        if plan["status"] in {"completed", "cancelled", "adjusted"}:
            raise DomainValidationError("已经结束的计划不能再删除步骤。")

        step = conn.execute(
            "SELECT * FROM action_plan_steps WHERE id = ? AND plan_id = ?",
            (step_id, plan_id),
        ).fetchone()
        if step is None:
            raise NotFoundError("这一步不存在。")
        if (
            step["status"] != "pending"
            or step["deadline_id"] is not None
            or step["schedule_id"] is not None
            or step["actual_seconds"] > 0
            or step["pomodoro_count"] > 0
            or step["interruption_count"] > 0
        ):
            raise DomainValidationError(
                "这一步已有执行记录或关联事项，不能删除；可以编辑、暂停或跳过它。"
            )
        running = conn.execute(
            "SELECT 1 FROM pomodoro_sessions WHERE action_step_id = ? AND status = 'running' LIMIT 1",
            (step_id,),
        ).fetchone()
        if running:
            raise DomainValidationError("这一步关联着正在进行的专注，请先结束专注。")

        count = conn.execute(
            "SELECT COUNT(*) AS n FROM action_plan_steps WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()["n"]
        if count <= 1:
            raise DomainValidationError(
                "计划至少保留一个步骤；如果不再需要这份计划，可以结束计划或删除未确认的草稿。"
            )

        conn.execute(
            "DELETE FROM action_plan_steps WHERE id = ? AND plan_id = ?",
            (step_id, plan_id),
        )
        remaining = conn.execute(
            "SELECT id FROM action_plan_steps WHERE plan_id = ? ORDER BY position, id",
            (plan_id,),
        ).fetchall()
        for position, row in enumerate(remaining):
            conn.execute(
                "UPDATE action_plan_steps SET position = ?, updated_at = ? WHERE id = ?",
                (position, now, row["id"]),
            )
        conn.execute(
            "UPDATE action_plans SET updated_at = ? WHERE id = ?",
            (now, plan_id),
        )
    return get_plan(plan_id)


def cancel_plan(plan_id: int) -> dict:
    """End a plan and settle its running pomodoros in one transaction."""
    from app.services import pomodoro_service

    now = utc_now()
    stamp = to_utc_iso(now)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = conn.execute(
            "SELECT id, status FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise NotFoundError("行动计划不存在。")
        if plan["status"] in {"completed", "adjusted"}:
            raise DomainValidationError("已经完成或结束的计划不需要再次结束。")

        if plan["status"] != "cancelled":
            # Change the plan state before touching its sessions. BEGIN IMMEDIATE
            # prevents a concurrent start_pomodoro() from slipping into this gap.
            conn.execute(
                "UPDATE action_plans SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (stamp, plan_id),
            )
            conn.execute(
                """UPDATE action_plan_steps
                   SET status = 'pending',
                       interruption_count = interruption_count + 1,
                       updated_at = ?
                   WHERE plan_id = ? AND status = 'active'""",
                (stamp, plan_id),
            )

        # Session, timeline, step totals and plan status commit or roll back together.
        # Also repairs any orphaned running session if an earlier cancellation was partial.
        pomodoro_service.cancel_running_for_plan(conn, plan_id, now)

    return get_plan(plan_id)


def confirm_plan(plan_id: int) -> dict:
    """把一份计划**确认**下来 ✓。

    ⚠️ 只有 `draft` / `adjusted` 能确认 ✗ —— 已确认的不能重复确认 ✓，
    别的状态（`active` / `completed` / `cancelled`）也不行 ✓。
    """
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM action_plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("行动计划不存在。")
        if row["status"] not in {"draft", "adjusted"}:
            raise DomainValidationError("当前计划不能确认。")
        conn.execute("UPDATE action_plan_steps SET confirmed_minutes=COALESCE(confirmed_minutes, estimated_minutes, minutes) WHERE plan_id=?", (plan_id,))
        conn.execute(
            "UPDATE action_plans SET status = 'confirmed', updated_at = ? WHERE id = ?",
            (now, plan_id),
        )
    # Read executable steps only after the confirmation transaction commits.
    return get_plan(plan_id)


def refresh_plan_status(plan_id: int) -> dict:
    """根据可执行步骤的真实状态更新计划状态。

    这是唯一的计划状态推进入口，避免接口各自修改状态造成分叉。
    """
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        plan = conn.execute("SELECT * FROM action_plans WHERE id = ?", (plan_id,)).fetchone()
        if plan is None:
            raise NotFoundError("行动计划不存在。")
        if plan["status"] in {"draft", "cancelled"}:
            return _with_steps(_row(plan))
        rows = conn.execute("SELECT status FROM action_plan_steps WHERE plan_id = ?", (plan_id,)).fetchall()
        statuses = [r["status"] for r in rows]
        if statuses and all(x in {"completed", "skipped"} for x in statuses):
            new_status = "completed" if all(x == "completed" for x in statuses) else "adjusted"
        elif any(x == "active" for x in statuses):
            new_status = "active"
        else:
            new_status = "confirmed"
        if new_status != plan["status"]:
            conn.execute("UPDATE action_plans SET status = ?, updated_at = ? WHERE id = ?", (new_status, now, plan_id))
            plan = conn.execute("SELECT * FROM action_plans WHERE id = ?", (plan_id,)).fetchone()
    return _with_steps(_row(plan))
