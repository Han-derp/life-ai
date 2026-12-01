import json

from app.core.exceptions import DomainValidationError, NotFoundError
from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection
from app.schemas.action_plan import ActionPlanCreate


def _row(row) -> dict:
    """行 → dict ✓。

    ⚠️ `steps_json` 的解析**兜底** ✗ —— 坏一行坏数据不该让整个列表 500 ✓。
    """
    try:
        steps = json.loads(row["steps_json"])
    except (TypeError, ValueError):
        steps = []
    if not isinstance(steps, list):
        steps = []

    return {
        "id": row["id"],
        "title": row["title"],
        "reason": row["reason"],
        "minimum_plan": row["minimum_plan"],
        "fallback_plan": row["fallback_plan"],
        "steps": steps,
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_plan(data: ActionPlanCreate) -> dict:
    """存一份计划 ✓ —— 状态从 `draft` 开始 ✓。

    ⚠️ **这里不确认** ✗ —— 确认是用户的动作 ✓（`confirm_plan()` ✓）。
    """
    now = to_utc_iso(utc_now())
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO action_plans (
                title, reason, minimum_plan, fallback_plan,
                steps_json, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)
            """,
            (
                data.title.strip(),
                data.reason,
                data.minimum_plan,
                data.fallback_plan,
                json.dumps(
                    [step.model_dump() for step in data.steps], ensure_ascii=False
                ),
                now,
                now,
            ),
        )
        return _row(
            conn.execute(
                "SELECT * FROM action_plans WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        )


def list_plans(status: str | None = None) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM action_plans WHERE (? IS NULL OR status = ?) ORDER BY id DESC",
            (status, status),
        ).fetchall()
    return [_row(row) for row in rows]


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
        conn.execute(
            "UPDATE action_plans SET status = 'confirmed', updated_at = ? WHERE id = ?",
            (now, plan_id),
        )
        return _row(
            conn.execute(
                "SELECT * FROM action_plans WHERE id = ?", (plan_id,)
            ).fetchone()
        )
