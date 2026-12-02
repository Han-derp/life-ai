import { post } from "./api.js";

const el = (id) => document.getElementById(id);

/**
 * 主界面情绪入口（会议纪要 §5.3）。
 *
 * ⚠️ 不新开一个聊天页 ✗：情绪支持和行动安排都在「今天」这一屏 ✓。
 * ⚠️ 复用 `/chat` ✓：他本来就该记得这次对话，情绪不需要单独一套存储。
 * ⚠️ AI 不可用时不弹错误 ✗：只给一句人话安抚，别让情绪入口变成又一个失败提示。
 */

let sending = false;

function renderReply(text) {
    const box = el("mood-reply");
    if (!box) return;
    box.hidden = false;
    box.textContent = text;
}

async function sendMood(raw) {
    const content = String(raw || "").trim();
    if (!content || sending) return;

    sending = true;
    renderReply("……");
    try {
        const data = await post("/chat", { content });
        renderReply(data.assistant_message.content);
    } catch (_) {
        renderReply("现在没法连上他。先喝口水、缓一缓，等会儿再跟我说也行。");
    } finally {
        sending = false;
    }
}

export function initMood() {
    const chips = el("mood-chips");
    if (!chips) return;

    chips.addEventListener("click", (event) => {
        const button = event.target.closest(".mood-chip");
        if (!button) return;
        sendMood(button.dataset.mood);
    });

    const form = el("mood-form");
    if (!form) return;
    form.addEventListener("submit", (event) => {
        event.preventDefault();
        const input = el("mood-input");
        sendMood(input.value);
        input.value = "";
    });
}
