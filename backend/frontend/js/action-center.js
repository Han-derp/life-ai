import { get, post, patch, remove } from "./api.js";
import { showDialog, showToast } from "./utils.js";
import { refreshToday } from "./today.js";

const el = (id) => document.getElementById(id);

/** 「卡在哪」的**中文标签** ✓ —— 和后端 `BLOCKING_TYPES` 一一对应 ✓。 */
const BLOCKING_LABELS = {
    unclear: "不知道先做什么",
    too_large: "启动困难",
    low_energy: "精力不够",
    time_pressure: "时间压力",
    stalled: "连续延期",
    blocked: "卡住了",
    review: "该复盘了",
};

const STATUS_LABELS = {
    draft: "草稿",
    adjusted: "调整过",
    confirmed: "已确认",
    active: "进行中",
    completed: "已完成",
    cancelled: "已取消",
};

const STEP_LABELS = {
    pending: "待做",
    active: "进行中",
    completed: "已完成",
    skipped: "已跳过",
};

function statePill(type) {
    if (!type) return null;
    const pill = document.createElement("span");
    pill.className = "plan-state";
    pill.textContent = BLOCKING_LABELS[type] || type;
    return pill;
}

function smallButton(text, onClick, danger = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = danger ? "mini-button danger" : "mini-button";
    button.textContent = text;
    button.addEventListener("click", onClick);
    return button;
}

function moreMenu(buttons, label = "更多") {
    const details = document.createElement("details");
    details.className = "action-more-menu";
    const summary = document.createElement("summary");
    summary.textContent = label;
    const menu = document.createElement("div");
    menu.className = "action-more-menu-items";
    for (const button of buttons.filter(Boolean)) {
        button.addEventListener("click", () => { details.open = false; });
        menu.append(button);
    }
    details.append(summary, menu);
    return details;
}

/** 一步的按钮 ✓ —— **按状态出现** ✓（不是五个全堆上去 ✗）。 */
function stepButtons(plan, step) {
    const box = document.createElement("span");
    box.className = "action-step-actions";

    const call = (path, body, ok) => async () => {
        try {
            await post(path, body || {});
            if (ok) showToast(ok, 3000);
            await loadPlans();
        } catch (error) {
            showToast(error.message, 5000);
        }
    };

    if (plan.status === "cancelled") {
        const note = document.createElement("span");
        note.className = "action-step-meta";
        note.textContent = "计划已结束";
        box.append(note);
        return box;
    }

    const base = `/action-plans/${plan.id}/steps/${step.id}`;
    const canExecute = ["confirmed", "active"].includes(plan.status);
    const secondary = [];

    if (step.status === "pending") {
        secondary.push(smallButton("编辑步骤", () => editStep(plan, step)));
        if (canExecute) {
            const start = smallButton("开始", call(`${base}/start`));
            start.classList.add("action-primary-button");
            box.append(start);
            secondary.push(smallButton("开始专注", () => startPomodoro(plan, step)));
            if (!step.deadline_id && !step.schedule_id) {
                secondary.push(smallButton("加入日程", () => materializeStep(plan, step)));
            }
            secondary.push(smallButton("跳过", () => skipStep(plan, step), true));
        }
        const canDelete =
            !step.started_at &&
            !step.deadline_id &&
            !step.schedule_id &&
            !(step.actual_seconds || 0) &&
            !(step.pomodoro_count || 0) &&
            !(step.interruption_count || 0);
        if (canDelete) secondary.push(smallButton("删除步骤", () => deleteStep(plan, step), true));
    } else if (step.status === "active") {
        const complete = smallButton("完成", call(`${base}/complete`, null, "这一步完成啦。"));
        complete.classList.add("action-primary-button");
        box.append(complete);
        secondary.push(smallButton("编辑步骤", () => editStep(plan, step)));
        secondary.push(smallButton("暂停", call(`${base}/pause`)));
        secondary.push(smallButton("跳过", () => skipStep(plan, step), true));
    } else if (step.status === "completed") {
        const note = document.createElement("span");
        note.className = "action-step-meta";
        note.textContent = "已完成";
        box.append(note);
    } else if (step.status === "skipped") {
        const note = document.createElement("span");
        note.className = "action-step-meta";
        note.textContent = "已跳过";
        box.append(note);
    }

    if (secondary.length) box.append(moreMenu(secondary));
    return box;
}

/**
 * ⑤ 从这一步**直接起一个番茄** ✓ —— 番茄绑到 `action_step_id` ✓。
 *
 * ⚠️ **不重写计时** ✗：走的是原本的 `POST /pomodoro/start` ✓，
 * 只是多带一个 `action_step_id` ✓。
 * 结束番茄时后端会把**实际耗时写回这一步** ✓（`record_pomodoro()` ✓）。
 *
 * ⚠️ 为什么这里是 `location.reload()` ✗：番茄面板在 `today.js` 里 ✓，
 * 而它没导出刷新函数 ✓ —— 重载比"偷偷只刷一半"诚实 ✓。
 */
async function startPomodoro(plan, step) {
    try {
        await post(`/action-plans/${plan.id}/steps/${step.id}/start`, {});
        await post("/pomodoro/start", {
            planned_minutes: step.estimated_minutes ?? step.minutes,
            action_step_id: step.id,
        });
        showToast("番茄已开始 —— 结束时用时会自动记到这一步。", 5000);
        setTimeout(() => location.reload(), 900);
    } catch (error) {
        showToast(error.message, 6000);
    }
}

async function editPlan(plan) {
    const ask = async (title, body, value) => showDialog({
        title, body, input: { value: value || "" },
        options: [{ value: "save", label: "下一步" }],
    });
    const title = await ask("修改计划标题", "", plan.title);
    if (!title || title.value !== "save" || !title.text.trim()) return;
    const reason = await ask("修改计划说明", "留空可以清除这段说明。", plan.reason);
    if (!reason || reason.value !== "save") return;
    const minimum = await ask("修改最低完成版本", "留空可以清除。", plan.minimum_plan);
    if (!minimum || minimum.value !== "save") return;
    const fallback = await ask("修改备用方案", "留空可以清除。", plan.fallback_plan);
    if (!fallback || fallback.value !== "save") return;
    try {
        await patch(`/action-plans/${plan.id}`, {
            title: title.text.trim(),
            reason: reason.text.trim() || null,
            minimum_plan: minimum.text.trim() || null,
            fallback_plan: fallback.text.trim() || null,
        });
        showToast("计划内容已更新，执行进度保持不变。", 4000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

async function deleteDraftPlan(plan) {
    const ask = await showDialog({
        title: "删除这份草稿？",
        body: "这份计划还没有确认，也没有执行记录。删除后草稿及其步骤将永久移除，无法恢复。",
        options: [{ value: "delete", label: "删除草稿", danger: true }],
    });
    if (!ask || ask.value !== "delete") return;
    try {
        await remove(`/action-plans/${plan.id}`);
        expandedPlans.delete(plan.id);
        showToast("草稿已删除。", 3000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

async function cancelPlan(plan) {
    const ask = await showDialog({
        title: "结束这份计划？",
        body: "计划会移入历史记录，未完成步骤将停止执行。已记录的专注时间会保留，已经创建的 DDL 和日程也不会被删除。",
        options: [{ value: "cancel", label: "结束计划", danger: true }],
    });
    if (!ask || ask.value !== "cancel") return;
    try {
        await post(`/action-plans/${plan.id}/cancel`, {});
        expandedPlans.set(plan.id, false);
        showToast("计划已结束，相关记录已保留。", 4000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

function planMoreMenu(plan) {
    const actions = [smallButton("编辑计划", () => editPlan(plan))];
    if (plan.status === "draft") {
        const hasExecution = (plan.executable_steps || []).some((step) =>
            step.status !== "pending" ||
            step.started_at ||
            step.deadline_id ||
            step.schedule_id ||
            (step.actual_seconds || 0) > 0 ||
            (step.pomodoro_count || 0) > 0 ||
            (step.interruption_count || 0) > 0
        );
        if (hasExecution) {
            actions.push(smallButton("结束并保留记录", () => cancelPlan(plan), true));
        } else {
            actions.push(smallButton("删除草稿", () => deleteDraftPlan(plan), true));
        }
    } else if (["confirmed", "active"].includes(plan.status)) {
        actions.push(smallButton("结束计划", () => cancelPlan(plan), true));
    }
    return moreMenu(actions);
}

async function editStep(plan, step) {
    const title = await showDialog({
        title: "修改步骤内容",
        body: "可以调整这一步的标题。",
        input: { value: step.title },
        options: [{ value: "next", label: "下一步" }],
    });
    if (!title || title.value !== "next" || !title.text.trim()) return;
    const minutes = await showDialog({
        title: "调整预计用时",
        body: "请输入 1–480 分钟。",
        input: { value: String(step.estimated_minutes ?? step.minutes ?? 25) },
        options: [{ value: "save", label: "保存修改" }],
    });
    if (!minutes || minutes.value !== "save") return;
    const value = Number(minutes.text);
    if (!Number.isInteger(value) || value < 1 || value > 480) {
        showToast("预计用时需为 1–480 的整数。", 4000);
        return;
    }
    try {
        await post(`/action-plans/${plan.id}/steps/${step.id}/adjust`, {
            title: title.text.trim(), minutes: value,
        });
        showToast("步骤内容已更新。", 3000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

async function skipStep(plan, step) {
    const ask = await showDialog({
        title: "跳过这一步",
        body: "今天不做了？写一句原因就行（以后复盘会用到，不写也可以）。",
        input: { value: "" },
        options: [{ value: "skip", label: "跳过" }],
    });
    if (!ask || ask.value !== "skip") return;
    try {
        await post(`/action-plans/${plan.id}/steps/${step.id}/skip`, {
            reason: (ask.text || "").trim() || null,
        });
        showToast("已跳过。", 3000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

async function deleteStep(plan, step) {
    const ask = await showDialog({
        title: "删除这一步？",
        body: "这一步尚未开始且没有执行记录。删除后无法恢复；已经关联的 DDL 或日程不会被删除。",
        options: [{ value: "delete", label: "删除步骤", danger: true }],
    });
    if (!ask || ask.value !== "delete") return;
    try {
        await remove(`/action-plans/${plan.id}/steps/${step.id}`);
        showToast("这一步已删除。", 3000);
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    }
}

/**
 * ③ 落地 ✓ —— **永远不会自动帮你塞进日历** ✗。
 *
 * 用户 2026-10-05 明确说："不要让系统默认把所有步骤都塞进日历，
 * 否则容易制造大量无效安排。"
 */
async function materializeStep(plan, step) {
    const kindPick = await showDialog({
        title: `「${step.title}」要放进哪儿？`,
        body:
            "这一句会被**同时**写成任务和行动步骤：\n\n" +
            "· 建成 DDL —— 适合有截止时间的（考试、交付）\n" +
            "· 建成日程 —— 适合有具体时间块的（今天 20:00 学习）\n\n" +
            "⚠️ 什么都不选 = 就当成行动步骤，不进日历。",
        options: [
            { value: "deadline", label: "建成 DDL" },
            { value: "schedule", label: "建成日程" },
            { value: "none", label: "不进日历" },
        ],
    });
    if (!kindPick) return;
    if (kindPick.value === "none") {
        showToast("好，它只留在行动步骤里。", 3500);
        return;
    }

    const isDeadline = kindPick.value === "deadline";
    const timeAsk = await showDialog({
        title: isDeadline ? "截止时间是什么时候？" : "开始时间是什么时候？",
        body: "按 2026-10-07 23:00 这样的写法填。",
        input: { value: "" },
        options: [{ value: "ok", label: "确定" }],
    });
    if (!timeAsk || timeAsk.value !== "ok") return;

    const when = (timeAsk.text || "").trim();
    if (!when) {
        showToast("时间不能空着。", 4000);
        return;
    }

    try {
        await post(`/action-plans/${plan.id}/steps/${step.id}/materialize`, {
            kind: isDeadline ? "deadline" : "schedule",
            due_at: isDeadline ? when : null,
            start_at: isDeadline ? null : when,
            // ⚠️ **幂等键** ✓（`MIGRATION_016` ✓）—— 同一次选择的重试复用同一个值 ✓，
            // 换个时间就是新的一次选择 ✓。这样网络抖动不会建出两个 DDL ✗。
            materialize_key: `step-${step.id}-${isDeadline ? "deadline" : "schedule"}-${when}`,
        });
        showToast(
            isDeadline
                ? "已建成 DDL ✓ —— 今天页的「DDL」卡片只显示最紧的那一条，点卡片能看全部。"
                : "已建成日程 ✓ —— 今天页的「日程」卡片只显示最近的那一条，点卡片能看全部。",
            6000,
        );
        await loadPlans();
        // ⚠️ 今天页的 **DDL / 日程卡片**也要刷新 ✗ ——
        // 不然 DDL 真的建好了 ✓，列表里却看不到 ✗（要手动刷新才知道 ✓）。
        await refreshToday();
    } catch (error) {
        showToast(error.message, 6000);
    }
}

/**
 * 「重要」/「困难」—— **两排独立的点** ✓（2026-10-05 第三轮 ✓）。
 *
 * ⚠️ 为什么不合并成一个"优先级" ✗（用户原话 ✓）：
 * **重要是价值判断，困难是执行负担** ✓ ——
 * "很重要但很容易"和"不重要但很难"必须能分别表达 ✓。
 *
 * ⚠️ 四档 0–3 ✓；**不传 = 没标记** ✓（和"标成 0"不是一回事 ✓）。
 */
function markControl(plan, step, key, label) {
    const wrap = document.createElement("span");
    wrap.className = "action-step-mark";

    const name = document.createElement("span");
    name.className = "action-step-mark-label";
    name.textContent = label;
    wrap.append(name);

    for (let level = 0; level <= 3; level += 1) {
        const dot = document.createElement("button");
        dot.type = "button";
        const value = step[key];
        const on = value !== null && value !== undefined && level <= value;
        dot.className = on ? "mark-dot on" : "mark-dot";
        dot.title = `${label} ${level} / 3`;
        dot.setAttribute("aria-label", `${label} ${level} 档`);
        dot.addEventListener("click", async () => {
            try {
                await post(`/action-plans/${plan.id}/steps/${step.id}/adjust`, {
                    [key]: level,
                });
                await loadPlans();
            } catch (error) {
                showToast(error.message, 5000);
            }
        });
        wrap.append(dot);
    }
    return wrap;
}

/** 一条**可执行**步骤 ✓（`executable_steps` ✓，不是 JSON 草案 ✓）。 */
function stepRow(plan, step) {
    const row = document.createElement("div");
    row.className = "action-step-row";

    const dot = document.createElement("span");
    dot.className = `action-step-dot ${step.status}`;

    const label = document.createElement("span");
    label.className = step.status === "completed" ? "action-step-title done" : "action-step-title";
    label.textContent = step.title;

    const meta = document.createElement("span");
    meta.className = "action-step-meta";
    const planned = step.estimated_minutes ?? step.minutes;
    const bits = [STEP_LABELS[step.status] || step.status];
    bits.push(
        step.actual_minutes
            ? `${step.actual_minutes} / ${planned} 分钟`
            : `${planned} 分钟`,
    );
    if (step.interruption_count) bits.push(`中断 ${step.interruption_count} 次`);
    if (step.pomodoro_count) bits.push(`${step.pomodoro_count} 个番茄`);
    // ⚠️ **落地了要看得见** ✗（2026-10-05 用户反馈 ✓）——
    // 不然点完「放日程」之后，步骤上一点痕迹都没有 ✓，
    // 而 DDL 卡片只显示"最紧的那一条" ✗ → 看起来就像**什么都没发生** ✗。
    if (step.deadline_id) bits.push("已进 DDL");
    if (step.schedule_id) bits.push("已进日程");
    meta.textContent = bits.join(" · ");

    row.append(dot, label, meta, stepButtons(plan, step));

    // ⚠️ **标记只给还没结束的步骤** ✗（2026-10-05 用户反馈 ✓）——
    // 做完 / 跳过的东西不用你再评分 ✓，两排点只会把已经很长的一张卡撑得更长 ✓。
    if (step.status === "pending" || step.status === "active") {
        const marks = document.createElement("div");
        marks.className = "action-step-marks";
        marks.append(markControl(plan, step, "importance", "重要"));
        marks.append(markControl(plan, step, "difficulty", "困难"));

        const disclosure = document.createElement("details");
        disclosure.className = "action-step-mark-disclosure";
        const summary = document.createElement("summary");
        summary.textContent = "调整重要程度与执行难度";
        disclosure.append(summary, marks);

        const wrapper = document.createElement("div");
        wrapper.append(row, disclosure);
        return wrapper;
    }

    return row;
}

function planProgress(plan) {
    const steps = plan.executable_steps || [];
    if (!steps.length) return "";
    const done = steps.filter((s) => s.status === "completed").length;
    const actual = steps.reduce((sum, s) => sum + (s.actual_minutes || 0), 0);
    return `${done} / ${steps.length} 步${actual ? ` · 实际 ${actual} 分钟` : ""}`;
}

/** 所有步骤都结束了 ✓（完成或跳过）—— **不依赖计划状态** ✗。 */
function allStepsSettled(plan) {
    const steps = plan.executable_steps || [];
    return (
        steps.length > 0 &&
        steps.every((step) => step.status === "completed" || step.status === "skipped")
    );
}

function planRow(plan, { primary = false, defaultExpanded = false } = {}) {
    const settled =
        ["completed", "adjusted", "cancelled"].includes(plan.status) || allStepsSettled(plan);
    const remembered = expandedPlans.get(plan.id);
    const expanded = remembered ?? defaultExpanded;

    const card = document.createElement("article");
    card.className = `action-plan-card${primary ? " primary-plan" : ""}`;

    const head = document.createElement("div");
    head.className = "action-plan-card-head";
    const titleGroup = document.createElement("div");
    titleGroup.style.minWidth = "0";

    const title = document.createElement("div");
    title.className = "action-plan-card-title";
    title.textContent = plan.title;
    titleGroup.append(title);

    const meta = document.createElement("div");
    meta.className = "action-plan-card-meta";
    const bits = [STATUS_LABELS[plan.status] || plan.status];
    if (plan.blocking_type) bits.push(BLOCKING_LABELS[plan.blocking_type] || plan.blocking_type);
    const progress = planProgress(plan);
    if (progress) bits.push(progress);
    meta.textContent = bits.join(" · ");
    titleGroup.append(meta);

    const pill = statePill(plan.blocking_type);
    head.append(titleGroup);
    if (pill) head.append(pill);
    card.append(head);

    const steps = plan.executable_steps || [];
    if (steps.length) {
        const done = steps.filter((step) => step.status === "completed").length;
        const bar = document.createElement("div");
        bar.className = "action-plan-progress";
        const fill = document.createElement("span");
        fill.style.width = `${Math.round((done / steps.length) * 100)}%`;
        bar.append(fill);
        card.append(bar);
    }

    if (expanded && plan.minimum_plan) {
        const minimum = document.createElement("div");
        minimum.className = "action-plan-minimum";
        minimum.textContent = `最低完成版本：${plan.minimum_plan}`;
        card.append(minimum);
    }

    if (expanded) {
        const list = document.createElement("div");
        list.className = "action-step-list";
        for (const step of steps) list.append(stepRow(plan, step));
        card.append(list);
    }

    const actions = document.createElement("div");
    actions.className = "action-plan-card-actions";

    if (plan.status === "draft") {
        const confirmButton = smallButton("确认计划", async () => {
            const ask = await showDialog({
                title: "确认这份计划？",
                body: "确认后，这些步骤就会成为你的行动清单；你仍然可以继续调整未开始的步骤。",
                options: [{ value: "confirm", label: "确认计划" }],
            });
            if (!ask || ask.value !== "confirm") return;
            try {
                await post(`/action-plans/${plan.id}/confirm`, {});
                showToast("计划已确认，可以开始行动啦。", 4000);
                await loadPlans();
            } catch (error) {
                showToast(error.message, 5000);
            }
        });
        confirmButton.classList.add("action-plan-confirm");
        actions.append(confirmButton);
    }
    const toggle = smallButton(
        expanded ? (settled ? "收起记录" : "收起步骤") : (settled ? "查看记录" : "查看步骤"),
        () => {
            expandedPlans.set(plan.id, !expanded);
            loadPlans();
        },
        false,
    );
    actions.append(toggle, planMoreMenu(plan));
    card.append(actions);
    return card;
}

function renderDraft(plan) {
    const box = el("action-plan-draft");
    if (!box) return;
    box.replaceChildren();

    if (plan.source === "template") {
        const warn = document.createElement("p");
        warn.className = "muted";
        warn.textContent =
            "⚠️ AI 这次没有生成成功 —— 下面是保底模板，你可以直接保存，或者重试一次。";
        box.append(warn);
    }

    const pill = statePill(plan.blocking_type);
    if (pill) box.append(pill);

    const headline = document.createElement("h3");
    const first = (plan.steps || [])[0];
    headline.textContent = first ? `现在先做：${first.title}` : plan.title;
    box.append(headline);

    const reason = document.createElement("p");
    reason.className = "muted";
    reason.textContent = plan.reason || "根据当前状态生成的初步方案。";
    box.append(reason);

    const list = document.createElement("div");
    list.className = "action-step-list";
    for (const step of plan.steps || []) {
        const row = document.createElement("div");
        row.className = "action-step-row";

        const dot = document.createElement("span");
        dot.className = "action-step-dot";

        const label = document.createElement("span");
        label.textContent = step.title;

        const meta = document.createElement("span");
        meta.className = "action-step-meta";
        meta.textContent = `${step.minutes} 分钟`;

        row.append(dot, label, meta);
        list.append(row);
    }
    box.append(list);

    if (plan.minimum_plan) {
        const minimum = document.createElement("p");
        minimum.className = "action-plan-minimum";
        minimum.textContent = `最低完成版本：${plan.minimum_plan}`;
        box.append(minimum);
    }
    if (plan.fallback_plan) {
        const fallback = document.createElement("p");
        fallback.className = "muted";
        fallback.textContent = `做不动时：${plan.fallback_plan}`;
        box.append(fallback);
    }

    const actions = document.createElement("div");
    actions.className = "item-actions";

    const save = document.createElement("button");
    save.type = "button";
    save.className = "primary-button";
    save.textContent = "保存这个方案";
    save.addEventListener("click", () => saveDraft(plan, save));
    actions.append(save);

    const discard = document.createElement("button");
    discard.type = "button";
    discard.className = "ghost-button";
    discard.textContent = "先不要";
    discard.addEventListener("click", () => {
        box.hidden = true;
        box.replaceChildren();
    });
    actions.append(discard);

    box.append(actions);
    box.hidden = false;
}

async function saveDraft(plan, button) {
    button.disabled = true;
    button.textContent = "保存中…";
    try {
        await post("/action-plans", {
            title: plan.title,
            reason: plan.reason,
            minimum_plan: plan.minimum_plan,
            fallback_plan: plan.fallback_plan,
            steps: plan.steps,
            blocking_type: plan.blocking_type,
            assumptions: plan.assumptions ?? [],
            needs_confirmation: plan.needs_confirmation ?? [],
        });
        showToast("已保存 —— 在下面点「确认」它才算定下来。", 5000);
        const box = el("action-plan-draft");
        box.hidden = true;
        box.replaceChildren();
        await loadPlans();
    } catch (error) {
        showToast(error.message, 5000);
    } finally {
        button.disabled = false;
        button.textContent = "保存这个方案";
    }
}

/** 用户主动展开过的计划状态；默认只展开当前最值得关注的一份。 */
const expandedPlans = new Map();

function isSettledPlan(plan) {
    return ["completed", "adjusted", "cancelled"].includes(plan.status) || allStepsSettled(plan);
}

async function loadPlans() {
    const container = el("action-plan-list");
    if (!container) return;
    container.replaceChildren();
    try {
        const plans = await get("/action-plans");
        const hasPending = plans.some((plan) => !isSettledPlan(plan));
        window.dispatchEvent(new CustomEvent("action-plans:refreshed", {
            detail: { hasPending },
        }));
        if (!plans.length) {
            const empty = document.createElement("div");
            empty.className = "empty-state";
            empty.textContent = "还没有行动计划。告诉糯米你想做的事，它会陪你整理出第一步。";
            container.append(empty);
            return;
        }

        const open = plans.filter((plan) => !isSettledPlan(plan));
        const history = plans.filter(isSettledPlan);
        open.sort((a, b) => {
            const activeA = (a.executable_steps || []).some((step) => step.status === "active");
            const activeB = (b.executable_steps || []).some((step) => step.status === "active");
            if (activeA !== activeB) return Number(activeB) - Number(activeA);
            const rank = { active: 0, confirmed: 1, draft: 2 };
            return (rank[a.status] ?? 9) - (rank[b.status] ?? 9) || b.id - a.id;
        });

        if (open.length) {
            container.append(planRow(open[0], { primary: true, defaultExpanded: true }));
        }

        if (open.length > 1) {
            const other = document.createElement("details");
            other.className = "action-plan-other";
            const summary = document.createElement("summary");
            summary.textContent = `其他计划（${open.length - 1}）`;
            const content = document.createElement("div");
            content.className = "action-plan-other-content";
            for (const plan of open.slice(1)) {
                content.append(planRow(plan));
            }
            other.append(summary, content);
            container.append(other);
        }

        if (history.length) {
            const archive = document.createElement("details");
            archive.className = "action-plan-history";
            const summary = document.createElement("summary");
            summary.textContent = `已完成与已结束（${history.length}）`;
            const content = document.createElement("div");
            content.className = "action-plan-history-content";
            for (const plan of history) {
                content.append(planRow(plan));
            }
            archive.append(summary, content);
            container.append(archive);
        }
    } catch (error) {
        showToast(error.message, 5000);
    }
}

export function initActionCenter() {
    const form = el("action-plan-form");
    if (!form) return;

    const submit = async (message) => {
        if (!message.trim()) return;
        const button = form.querySelector("button");
        button.disabled = true;
        button.textContent = "正在整理…";
        try {
            renderDraft(await post("/action-plans/draft", { message }));
        } catch (error) {
            showToast(error.message, 3800);
        } finally {
            button.disabled = false;
            button.textContent = "帮我安排";
        }
    };

    form.addEventListener("submit", (event) => {
        event.preventDefault();
        submit(el("action-plan-input").value);
    });

    document
        .querySelectorAll(".action-quick")
        .forEach((button) =>
            button.addEventListener("click", () => {
                el("action-plan-input").value = button.dataset.prompt;
                submit(button.dataset.prompt);
            }),
        );

    // ⚠️ 番茄钟面板在 `today.js` 里 ✓ —— 它结束/取消后，**实际耗时**会写回步骤 ✓，
    // 但这边显示的是**上一次拉取的**数据 ✗ → 听它的刷新事件，重新拉一次 ✓。
    window.addEventListener("today:refreshed", () => loadPlans());

    loadPlans();
}
