import { get, post } from "./api.js";
import { showToast } from "./utils.js";

const el = (id) => document.getElementById(id);

const STATUS_LABELS = {
    draft: "草稿",
    adjusted: "调整过",
    confirmed: "已确认",
    active: "进行中",
    completed: "已完成",
    cancelled: "已取消",
};

/** 步骤 → 多行文本 ✓（一律 `textContent` ✓，不拼 HTML ✗）。 */
function stepsText(plan) {
    return (plan.steps || [])
        .map((step, index) => `${index + 1}. ${step.title}（${step.minutes} 分钟）`)
        .join("\n");
}

/**
 * 渲染 AI 给的草稿 ✓。
 *
 * ⚠️ **两处对原版的修正** ✗（2026-10-05）：
 *
 * 1. **AI 没成功时必须说出来** ✗ —— 后端会带 `source: "template"` ✓；
 *    原版不看它 ✗ → 用户分不清"这是 AI 想的"还是"保底模板" ✓
 * 2. **必须能保存** ✗ —— 原版只渲染 ✗ → 计划永远进不了库 ✓；
 *    这里补「保存这个方案」✓（存成 `draft` ✓，列表里再「确认」✓）
 */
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

    const title = document.createElement("h3");
    title.textContent = plan.title;

    const reason = document.createElement("p");
    reason.className = "muted";
    reason.textContent = plan.reason || "根据当前状态生成的初步方案。";

    const list = document.createElement("div");
    list.className = "action-step-list";
    for (const step of plan.steps || []) {
        const row = document.createElement("div");
        row.className = "action-step-row";
        row.textContent = `${step.title} · ${step.minutes} 分钟`;
        list.append(row);
    }

    const minimum = document.createElement("p");
    minimum.className = "action-plan-minimum";
    minimum.textContent = `最低完成：${plan.minimum_plan || "先完成第一步"}`;

    box.append(title, reason, list, minimum);

    if (plan.fallback_plan) {
        const fallback = document.createElement("p");
        fallback.className = "action-plan-minimum";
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

function planRow(plan) {
    const row = document.createElement("div");
    row.className = "evidence-row";

    const body = document.createElement("div");

    const title = document.createElement("div");
    title.className = "item-title";
    title.textContent = plan.title;

    const meta = document.createElement("div");
    meta.className = "evidence-meta muted";
    meta.textContent = STATUS_LABELS[plan.status] || plan.status;
    body.append(title, meta);

    if (plan.minimum_plan) {
        const minimum = document.createElement("div");
        minimum.className = "evidence-meta muted";
        minimum.textContent = `最低完成：${plan.minimum_plan}`;
        body.append(minimum);
    }

    const steps = document.createElement("div");
    steps.className = "evidence-meta muted";
    steps.style.whiteSpace = "pre-line";
    steps.textContent = stepsText(plan);
    body.append(steps);

    const actions = document.createElement("div");
    actions.className = "item-actions";
    if (plan.status === "draft" || plan.status === "adjusted") {
        const confirm = document.createElement("button");
        confirm.type = "button";
        confirm.className = "mini-button";
        confirm.textContent = "确认";
        confirm.addEventListener("click", async () => {
            try {
                await post(`/action-plans/${plan.id}/confirm`, {});
                showToast("已确认。", 4000);
                await loadPlans();
            } catch (error) {
                showToast(error.message, 5000);
            }
        });
        actions.append(confirm);
    }

    row.append(body, actions);
    return row;
}

async function loadPlans() {
    const container = el("action-plan-list");
    if (!container) return;
    container.replaceChildren();
    try {
        const plans = await get("/action-plans");
        if (!plans.length) return; // 空的时候别占地方 ✓
        for (const plan of plans.slice(0, 10)) container.append(planRow(plan));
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

    loadPlans();
}
