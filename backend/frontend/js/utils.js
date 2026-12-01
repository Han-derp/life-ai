export function localDisplay(iso, withDate = true) {
    if (!iso) return "";
    const text = iso.slice(0, 16).replace("T", " ");
    return withDate ? text : text.slice(11);
}

export function toDatetimeLocalValue(date = new Date()) {
    const pad = (v) => String(v).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function todayHuman() {
    return new Intl.DateTimeFormat("zh-CN", {
        month: "long",
        day: "numeric",
        weekday: "long",
    }).format(new Date());
}

export function escapeText(value) {
    return String(value ?? "");
}

export function showToast(message, duration = 2400) {
    const toast = document.getElementById("toast");
    toast.textContent = message;
    toast.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
        toast.hidden = true;
    }, duration);
}

export function setBusy(button, busy, busyText = "处理中…") {
    if (!button) return;
    if (busy) {
        button.dataset.originalText = button.textContent;
        button.textContent = busyText;
        button.disabled = true;
    } else {
        button.textContent = button.dataset.originalText || button.textContent;
        button.disabled = false;
    }
}

// ---------- 自绘弹层 ----------
//
// ⚠️ 刻意不用 `window.confirm` / `window.prompt`：
// 破坏性操作要**一次摆清所有选项**（只删聊天 / 连记忆一起删 / 连档案也抹掉），
// 而原生对话框只能问是非；而且它的样式和界面其余部分完全对不上。
//
// 约定：**总是** resolve 成 `{ value, text }`。
// `value` = 你点的那一项（点取消或空白处是 null），`text` = 输入框的值（没输入框时是 ""）。

// ⚠️⚠️ 它必须是 **`<dialog>` + `showModal()`** ✗ —— 不能是一个 `position: fixed` 的 div ✓。
//
// ## 为什么（2026-10-06 用户实测抓到）
//
// 用户原话："展开详情页后，如果删除某个日程 / ddl / 习惯，
// 删除界面被压在详情页下面，需要关掉详情页才能点掉删除。"
//
// 病因：`showModal()` 打开的 `<dialog>` 会被放进浏览器的 **top layer** ✓，
// 那是**凌驾于所有 z-index 之上**的一层 ✗ ——
// 所以这个确认层无论 `z-index: 9999` 都压不过它 ✓（改成 div 就是白改 ✓）。
//
// 修法：确认层自己也 `showModal()` ✓ —— 两个 modal 是**后开的在上面** ✓，
// 于是"在详情页里再点删除"就有了第二个 top-layer 元素 ✓。
//
// ⚠️ 顺带修掉一个从来没被发现的问题：Esc 关掉它时，等它的那行代码会**永远挂住** ✗
//（promise 永远不 settle —— 不报错、没反应 ✓）。所以下面必须监听 `close` ✓。

let dialogLayer = null;
let resolveDialog = null;

function finishDialog(value, text) {
    const resolve = resolveDialog;
    resolveDialog = null;
    // ⚠️ 先 resolve、再 close ✓ —— 反过来的话，`close` 事件会看到
    // `resolveDialog` 还在，于是又进来一次 ✓（靠这个顺序保证不重入 ✓）。
    if (resolve) resolve({ value, text });
    if (dialogLayer) {
        if (dialogLayer.open) dialogLayer.close();
        dialogLayer.replaceChildren();
    }
}

export function showDialog({ title, body = "", input = null, options = [] }) {
    if (!dialogLayer) {
        dialogLayer = document.createElement("dialog");
        dialogLayer.className = "dialog-layer";
        // 点空白处 = 取消 ✓（modal dialog 的 `::backdrop` 被点时，
        // 事件目标就是 dialog 元素本身 ✓）。
        dialogLayer.addEventListener("click", (event) => {
            if (event.target === dialogLayer) finishDialog(null, "");
        });
        // ⚠️ Esc（以及任何别的关法）也必须**结算**这个 promise ✗ ——
        // 否则等它的那行代码会永远挂住 ✓。
        dialogLayer.addEventListener("close", () => {
            if (resolveDialog) finishDialog(null, "");
        });
        document.body.append(dialogLayer);
    }

    dialogLayer.replaceChildren();

    const card = document.createElement("div");
    card.className = "dialog-card";

    const heading = document.createElement("h3");
    heading.textContent = title;
    card.append(heading);

    if (body) {
        const text = document.createElement("div");
        text.className = "dialog-body";
        text.textContent = body;
        card.append(text);
    }

    let field = null;
    if (input) {
        field = document.createElement("textarea");
        field.className = "dialog-input";
        field.rows = 3;
        field.value = input.value ?? "";
        card.append(field);
    }

    const actions = document.createElement("div");
    actions.className = "dialog-actions";

    for (const option of options) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `dialog-button${option.danger ? " danger" : ""}`;
        button.textContent = option.label;
        if (option.hint) button.title = option.hint;
        button.addEventListener("click", () =>
            finishDialog(option.value, field ? field.value : ""),
        );
        actions.append(button);
    }

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "dialog-button ghost";
    cancel.textContent = "取消";
    cancel.addEventListener("click", () => finishDialog(null, ""));
    actions.append(cancel);

    card.append(actions);
    dialogLayer.append(card);
    if (!dialogLayer.open) dialogLayer.showModal();
    if (field) field.focus();

    return new Promise((resolve) => {
        resolveDialog = resolve;
    });
}
