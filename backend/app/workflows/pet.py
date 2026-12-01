"""桌宠状态（DEVELOPMENT_PLAN v2.0 · S9）。

AIRI 那边要"桌宠状态反映她的心情"。这里给她算一个心情，但有三条自我约束：

1. **心情只能从事实推出来**（不变量 4）。不是随机换表情，也不是营业式的热情。
2. **这是个拉取端点，从不推送。** 所以方案说的"不发通知"是结构上成立的，
   而不是靠自律。
3. **心情的表述里不出现天数。** "你有 3 天没说话"这种话，即使在状态里也不说。
   语气底线（`workflows/tone.py`）管的是她说出口的话；
   但这里我选择连内部状态也不这么算——一个会计数的宠物，表情也会变成考勤。
"""

from datetime import date, datetime

from app.core.config import APP_TIMEZONE
from app.core.time_utils import local_date_of
from app.scheduler import clock
from app.workflows import baseline, proactive

MOOD_CALM = "calm"
MOOD_CONCERNED = "concerned"
MOOD_WORRIED = "worried"
MOOD_MISSING = "missing"

MOOD_LABELS = {
    MOOD_CALM: "平静",
    MOOD_CONCERNED: "有点担心你",
    MOOD_WORRIED: "在替你着急",
    MOOD_MISSING: "安静地等着",
}


def current_mood(moment: datetime | None = None) -> dict:
    """她现在的心情。按重要度排序，第一个是主表情。"""
    now = moment or clock.now_utc()

    moods: list[str] = []
    reasons: list[str] = []

    alert_kinds = {alert["kind"] for alert in baseline.list_alerts()}
    if baseline.KIND_LATE_NIGHT in alert_kinds:
        moods.append(MOOD_CONCERNED)
        reasons.append("注意到你这几天睡得越来越晚")
    if baseline.KIND_DEADLINE_STALL in alert_kinds:
        moods.append(MOOD_WORRIED)
        reasons.append("有件事快到期了，你却一直没动它")

    last_user = proactive.latest_user_message_at()
    if last_user is not None:
        # 和 `workflows/proactive._silent_days` 同一个口径：**当地自然日**。
        silent_days = (
            clock.local_date(now)
            - date.fromisoformat(local_date_of(last_user, APP_TIMEZONE))
        ).days
        if silent_days >= proactive.SILENCE_SHORT_DAYS:
            moods.append(MOOD_MISSING)
            reasons.append("你有阵子没出现，但没有去打扰你")

    if not moods:
        moods = [MOOD_CALM]
        reasons = ["没什么异常，日子照常过"]

    return {
        "mood": moods[0],
        "label": MOOD_LABELS[moods[0]],
        "moods": moods,
        "reasons": reasons,
    }
