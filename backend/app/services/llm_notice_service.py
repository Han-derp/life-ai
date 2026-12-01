"""云端回退的留痕（用户明确要求："要告诉我一声"）。

MODEL_USAGE_SPEC §5.4 要求"extract 回退云端时**并记录日志**"。
但**日志没人看** —— 而这一步回退的后果是
"你以为只在本机的东西上云了"，那恰好是整套隐私设计的核心承诺。

所以这个模块把回退事实**存进数据库**，让界面能显示出来。
用 `app_settings` 这张键值表，**不需要 migration**。

语义：`current()` 非空 = "上一次记忆抽取走了云端"。
下一次**走本地成功**时由调用方 `clear()` —— 那时那句话才不再成立。
"""

import json

from app.core.time_utils import to_utc_iso, utc_now
from app.database.connection import get_connection

NOTICE_KEY = "llm_cloud_fallback"


def note_cloud_fallback(task: str, provider: str, reason: str) -> dict:
    """记下"这一步的原话上云了"。"""
    payload = {
        "task": task,
        "provider": provider,
        "reason": reason,
        "at": to_utc_iso(utc_now()),
    }
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                          updated_at = excluded.updated_at
            """,
            (NOTICE_KEY, json.dumps(payload, ensure_ascii=False), payload["at"]),
        )
    return payload


def clear() -> None:
    """清掉留痕。**只在"走本地成功"时调用** —— 那时它才不再成立。"""
    with get_connection() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (NOTICE_KEY,))


def current() -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (NOTICE_KEY,),
        ).fetchone()

    if row is None or not row["value"]:
        return None
    try:
        payload = json.loads(row["value"])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None
