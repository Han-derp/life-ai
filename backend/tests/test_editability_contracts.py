from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def read(path):
    return path.read_text(encoding="utf-8")


def test_ddl_priority_display_preserves_quadrants_and_exact_axis_positions():
    html = read(FRONTEND / "index.html")
    js = read(FRONTEND / "js" / "ddl-pool.js")
    css = read(FRONTEND / "js" / "ddl-pool.css")
    assert 'id="pool-water"' in html
    assert 'id="pool-fish-layer"' in html
    assert 'id="pool-checkin-dialog"' in html
    assert 'class="pool-quad q1"' in html
    assert 'class="pool-quad q2"' in html
    assert 'class="pool-quad q3"' in html
    assert 'class="pool-quad q4"' in html
    assert 'id="pool-task-list"' not in html
    assert "export function layout(" in js
    assert "const PRIORITY_Y =" in js
    assert "function urgencyFraction(item)" in js
    assert "for (let round = 0; round < 36; round += 1)" not in js
    assert "const minX =" not in js
    assert ".pool-fish" in css
    label_start = css.index(".fish-label {")
    assert "position: absolute" in css[label_start:label_start + 300]
    assert "pool-task-row" not in css


def test_ddl_quadrant_axes_keep_all_six_priority_levels_and_urgency_threshold():
    js = read(FRONTEND / "js" / "ddl-pool.js")
    assert "const HIGH_PRIORITY_MIN = 3" in js
    assert "const PRIORITY_Y = { 5: 0.19, 4: 0.315, 3: 0.44, 2: 0.565, 1: 0.7225, 0: 0.88 }" in js
    assert "hours <= 48" in js
    assert 'item.urgency === "overdue"' in js


def test_all_manual_today_records_have_frontend_edit_routes():
    today = read(FRONTEND / "js" / "today.js")
    for path in ("/schedule/", "/deadlines/", "/habits/", "/timeline/"):
        assert "patch(`" + path in today
    assert 'actionButton("编辑"' in today
    assert 'actionButton("重新打开"' in today


def test_numeric_habit_checkins_have_an_explicit_correction_path():
    today = read(FRONTEND / "js" / "today.js")
    schema = read(ROOT / "app" / "schemas" / "habit.py")
    service = read(ROOT / "app" / "services" / "habit_service.py")
    assert 'actionButton("更正今日记录"' in today
    assert "replace_existing: bool = False" in schema
    assert "data.replace_existing" in service


def test_manual_timeline_edits_are_separated_from_automatic_records():
    service = read(ROOT / "app" / "services" / "timeline_service.py")
    today = read(FRONTEND / "js" / "today.js")
    assert 'row["source_type"] != "manual"' in service
    assert 'item.source_type === "manual"' in today
    assert "自动生成的时间轴记录不能删除" in service


def test_destructive_operations_explain_their_consequences_before_execution():
    today = read(FRONTEND / "js" / "today.js")
    her = read(FRONTEND / "js" / "her.js")
    settings = read(FRONTEND / "js" / "settings.js")
    assert "无法恢复" in today or "不能恢复" in today
    assert "不能直接撤销" in her
    assert "不能撤销" in settings


def test_home_reminder_is_one_warm_generic_message():
    reminders = (FRONTEND / "js" / "reminders.js").read_text("utf-8")
    assert "hasPendingItems()" in reminders
    assert "action-plans:refreshed" in reminders
    assert "reminder-message" in reminders
    assert "for (const item" not in reminders
    assert "item.title" not in reminders
    assert "item.action" not in reminders
    assert "box.hidden = false" in reminders


def test_action_center_uses_compact_plan_groups_and_secondary_menus():
    action_center = (FRONTEND / "js" / "action-center.js").read_text("utf-8")
    html = read(FRONTEND / "index.html")
    assert 'id="action-plan-list" class="action-plan-list"' in html
    assert "function moreMenu(" in action_center
    assert "action-plan-other" in action_center
    assert "action-plan-history" in action_center
    assert 'remove(`/action-plans/${plan.id}`)' in action_center
    assert 'post(`/action-plans/${plan.id}/cancel`' in action_center
    assert 'remove(`/action-plans/${plan.id}/steps/${step.id}`)' in action_center


def test_chat_hides_internal_context_and_explains_user_facing_purpose():
    html = read(FRONTEND / "index.html")
    css = read(FRONTEND / "style.css")
    chat = (FRONTEND / "js" / "chat.js").read_text("utf-8")
    assert 'id="context-panel" class="context-panel" aria-label="高级上下文设置" hidden' in html
    assert "和你的伙伴聊聊" in html
    assert "心情" in html and "理清遇到的难题" in html
    assert ".context-panel { display: none !important; }" in css
    assert "token" not in chat.lower()
    assert "模型服务地址" not in chat


def test_settings_keep_developer_configuration_collapsed_by_default():
    html = read(FRONTEND / "index.html")
    assert 'class="settings-advanced"' in html
    assert 'class="settings-advanced settings-advanced-secondary"' in html
    assert "AI 服务由 Life AI 提供" in html
    assert "日常使用不需要填写 API Key" in html
    assert 'id="settings-api-key"' in html
    assert 'id="settings-api-key"' in html.split('class="settings-advanced"', 1)[1]
    assert "settings-advanced-toggle" in read(FRONTEND / "style.css")


def test_quadrant_keeps_exact_coordinates_and_uses_soft_life_ai_palette():
    js = (FRONTEND / "js" / "ddl-pool.js").read_text("utf-8")
    css = (FRONTEND / "js" / "ddl-pool.css").read_text("utf-8")
    assert "export function layout(" in js
    assert "const PRIORITY_Y =" in js
    assert "function urgencyFraction(item)" in js
    assert "No collision-relaxation step is allowed" in js
    assert "linear-gradient(155deg, #f5f1fc" in css
    assert ".pool-fish-art" in css
    assert "pool-shimmer" in css
