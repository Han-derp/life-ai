import { hasPendingItems } from "./today.js";

const el = (id) => document.getElementById(id);
let hasOpenActionPlan = false;

function render() {
    const box = el("reminder-strip");
    if (!box) return;

    const hasPending = hasPendingItems() || hasOpenActionPlan;
    box.replaceChildren();

    const row = document.createElement("div");
    row.className = "reminder-row";

    const icon = document.createElement("span");
    icon.className = "reminder-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = hasPending ? "☀" : "♡";

    const copy = document.createElement("div");
    copy.className = "reminder-copy";

    const title = document.createElement("strong");
    title.className = "reminder-title";
    title.textContent = hasPending ? "今天也慢慢来" : "今天没有待办";

    const message = document.createElement("span");
    message.className = "reminder-message";
    message.textContent = hasPending
        ? "不用一次完成所有事情，先从一件最合适的小事开始吧。"
        : "给自己一点自由时间吧，想做什么时再慢慢安排。";

    copy.append(title, message);
    row.append(icon, copy);
    box.append(row);
    box.hidden = false;
}

export function initReminders() {
    const box = el("reminder-strip");
    if (!box) return;
    render();
    window.addEventListener("today:refreshed", render);
    window.addEventListener("action-plans:refreshed", (event) => {
        hasOpenActionPlan = Boolean(event.detail?.hasPending);
        render();
    });
}

export const refreshReminders = render;
