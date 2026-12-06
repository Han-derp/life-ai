import { get, post, put } from "./api.js";
import { THEMES, applyTheme, currentTheme } from "./theme.js";
import { showToast } from "./utils.js";
// 照片上传 / 删除走 pet.js：**绝不能**用 api.js 的 post(path, body)（它强制 JSON，
// 会把 multipart 的 boundary 写死 → 后端 400，见 07 §12 差异 1 第 2 条）。
import { deletePetPhoto, presetOptions, presetThumbUrl, uploadPetPhoto } from "./pet.js";

const el = (id) => document.getElementById(id);

// 每个任务在界面上说什么 —— 用他的话，不用术语
const TASK_LABELS = {
    chat: "聊天回复",
    extract: "记忆抽取",
    impression: "印象归纳",
    review: "每日复盘",
    vision: "图片识别",
    // R15：它曾经走 `chat` —— 独立出来是为了以后改聊天模型时不会静默带上它 ✓
    deadline_breakdown: "DDL 拆解",
};

const MODEL_NOTES = {
    "deepseek-flash": "deepseek-flash（推荐：支持图片，缓存命中后近乎免费）",
    "deepseek-v4-pro": "deepseek-v4-pro（不需要：不支持图片，贵一个数量级）",
};

// ---------- 你家的它：照片 / 选角 / 名字（07 §3 v1.4 / §12 差异 1） ----------
//
// ⚠️ 三种格式之外一律不收：gif / svg 不是"再小一点就能用"，
//    而是**会动 / 会带脚本**的东西 —— 在 `accept` 这一步就挡住（08 §4 第 2 条）。
const PHOTO_ACCEPT = "image/jpeg,image/png,image/webp";

// 名字上限：卡片那一行放得下的字数，超了会在 .pet-meta 里折行（07 §3）。
const PET_NAME_MAX = 12;

function renderStatus(status) {
    el("settings-key-state").textContent = status.api_key_configured
        ? `已配置（${status.api_key_hint}）`
        : "还没配置 —— 他暂时无法说话";
    el("settings-key-state").classList.toggle("ready", status.api_key_configured);

    const select = el("settings-model");
    const models = [...new Set([...status.recommended_models, status.model])];
    select.replaceChildren();
    for (const model of models) {
        select.appendChild(new Option(MODEL_NOTES[model] || model, model));
    }
    select.value = status.model;

    const routing = el("settings-routing");
    routing.replaceChildren();
    for (const [task, provider] of Object.entries(status.providers)) {
        const row = document.createElement("div");
        row.className = "settings-row";
        const name = document.createElement("span");
        name.textContent = TASK_LABELS[task] || task;
        const value = document.createElement("strong");
        value.textContent = provider === "ollama" ? "本地 · 不出本机" : "云端";
        value.classList.toggle("local", provider === "ollama");
        row.append(name, value);
        routing.appendChild(row);
    }

    el("settings-env-path").textContent = status.env_path;
}

// ---------- 运行模式（设计裁决 Q1★ / R-4） ----------
//
// 「全本地」和「云端回退」是两种模式，不是两个选项。
// 开关上必须写**这台机器的实测延迟** —— "质量差"和"要等一分钟"是两回事：
// 前者用户能接受，后者是可用性消失。

function modeCard({ name, hint, active, onPick }) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = `mode-card${active ? " active" : ""}`;

    const title = document.createElement("strong");
    title.textContent = name;
    const note = document.createElement("span");
    note.className = "mode-line";
    note.textContent = hint;
    card.append(title, note);

    card.addEventListener("click", onPick);
    return card;
}

/**
 * 三选一的卡：**192 档缩略图**（07 §4.1）+ 中文名 + 「现在是它 / 换成它」✓。
 *
 * ⚠️ 缩略图必须自带降级：webp 坏了换 png；两级都坏就把 `<img>` 摘掉只留底色 ——
 *    07 §7 的红线是「绝不显示浏览器破图图标」。
 */
function presetCard({ key, name, active, onPick }) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = `mode-card${active ? " active" : ""}`;
    card.dataset.preset = key;

    const thumb = document.createElement("img");
    thumb.className = "pet-preset-thumb";
    thumb.alt = "";
    thumb.loading = "lazy";
    thumb.decoding = "async";
    thumb.src = presetThumbUrl(key);
    thumb.addEventListener("error", () => {
        if (!thumb.dataset.retried) {
            thumb.dataset.retried = "1";
            thumb.src = presetThumbUrl(key).replace(/\.webp$/, ".png");
            return;
        }
        thumb.remove();     // 两级都没了：只留底色，不显示破图
    });

    const title = document.createElement("strong");
    title.textContent = name;
    const note = document.createElement("span");
    note.className = "mode-line";
    note.textContent = active ? "现在是它" : "换成它";

    card.append(thumb, title, note);
    card.addEventListener("click", onPick);
    return card;
}

/** 一个按钮干一件慢事：禁用 + 换字 + 失败统一 toast（照片要编码，会慢一秒左右）。 */
async function withBusy(button, busyText, job) {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = busyText;
    try {
        await job();
    } catch (error) {
        showToast(error.message, 6000);
    } finally {
        button.disabled = false;
        button.textContent = label;
    }
}

async function pickMode(localOnly) {
    try {
        await post("/settings", { local_only: localOnly });
        // 现在**立刻生效**（消费方持有的是 provider 代理 ✓）——
        // 以前这里写的是"请重启后端"，那笔债已经拆了 ✓。
        showToast("已保存，已生效。", 4500);
        await loadSettings();
    } catch (error) {
        showToast(error.message, 6000);
    }
}

function renderMode(status) {
    const box = el("settings-mode");
    box.replaceChildren();

    const row = document.createElement("div");
    row.className = "mode-row";
    row.append(
        modeCard({
            name: "全本地",
            hint: "她完全在这台电脑上 —— 一句话都不出去。",
            active: Boolean(status.local_only),
            onPick: () => pickMode(true),
        }),
        modeCard({
            name: "云端（默认）",
            // ⚠️ 原来是"只有记忆库存本机" ✗ —— 那句话不准确：
            // 记忆的**内容**会随 prompt 一起上云（那是他被"看见"的方式 ✓）。
            hint: "她跑在云端 —— 你说的每一句都会离开这台电脑。",
            active: !status.local_only,
            onPick: () => pickMode(false),
        }),
    );
    box.append(row);

    // ⚠️ 这两句都是实话，而且必须**常驻显示**：
    // 隐私裁决 Q1 要求"开关上必须写实测延迟"——
    // "质量差"和"要等一分钟"是两回事 ✓。
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = status.local_only
        ? "⚠️ 全本地：本地模型首字约 65 秒（你这台机器实测）；看图要用带 vl 的模型 ✓。"
        : "⚠️ 云端回退：你说的每句话 + 记忆 + 今天的数据都会上云。本机跑不动时的退路。";
    box.append(note);
    box.append(localModelPicker(status));
}

// 本地模型：**只能从本机已经 pull 好的里挑**。
// 让用户手填一个没下载过的名字，只会得到一句难懂的报错 ——
// 和当初 deepseek-chat 那次是同一类坑 ✗。
function localModelPicker(status) {
    const current = status.ollama?.model || "";
    const installed = status.ollama_models || [];

    const wrapper = document.createElement("div");
    wrapper.className = "mode-picker-box";

    const row = document.createElement("div");
    row.className = "mode-picker";

    const label = document.createElement("span");
    label.textContent = "本地模型";
    row.append(label);

    if (!installed.length) {
        const empty = document.createElement("span");
        empty.className = "muted";
        empty.textContent = `读不到本机模型（Ollama 没运行？）。当前配置：${current || "未设置"}`;
        row.append(empty);
        wrapper.append(row);
        return wrapper;
    }

    const select = document.createElement("select");
    select.id = "settings-ollama-model";
    for (const name of installed) {
        const option = document.createElement("option");
        option.value = name;
        // ⚠️ 名字里带 vl 的是**视觉**模型。文档实测它当聊天模型时
        // 会说"我是通义千问""我没有情感"，而且只有 7.6 tok/s ✗ ——
        // 直接标在选项上，别让用户选完才发现。
        option.textContent = /vl/i.test(name)
            ? `${name}（视觉模型，别当聊天用）`
            : name;
        option.selected = name === current;
        select.append(option);
    }

    const save = document.createElement("button");
    save.type = "button";
    save.className = "ghost-button";
    save.textContent = "换这个";
    save.title = "本地模型同时管着聊天和记忆抽取 —— 换它等于整体换";
    save.addEventListener("click", async () => {
        if (select.value === current) {
            showToast("已经是这个模型了。", 3000);
            return;
        }
        try {
            await post("/settings", { ollama_model: select.value });
            showToast("已保存，已生效。", 4500);
            await loadSettings();
        } catch (error) {
            showToast(error.message, 7000);
        }
    });

    row.append(select, save);
    wrapper.append(row);

    const hint = document.createElement("p");
    hint.className = "muted";
    // 视觉模型能同时聊天和看图 —— 本地模式下一个模型全包 ✓。
    // 纯文本模型会被 Ollama 忽略 images（不报错），所以必须在这里**说清楚**，
    // 否则用户会一直奇怪"她怎么看不见我的图" ✗。
    hint.textContent = /vl/i.test(current)
        ? "当前这个是视觉模型：聊天和看图都用它，本地模式下一个模型全包。"
        : "当前这个看不见图（纯文本模型）。想让本地也能看图，选带「视觉模型」的那个。";
    wrapper.append(hint);

    return wrapper;
}

// ---------- 三档模型（陪聊 / 硬核 / 看图） ----------
//
// 用户要求：把任务按"需要什么能力"分开，自己在界面上填模型。
//   · 陪聊 → 要人格一致、语气像人
//   · 硬核 → 要听话、严格 JSON、不编造（不变量 5 靠它）
//   · 看图 → 要多模态
//
// ⚠️ 字段**留空就沿用左边那块「默认配置」** —— 所以不动它也完全正确 ✓。
// ⚠️ 档里的配置**改完不用重启**（provider 每次调用都读档 ✓），
//    这比"运行模式"那个开关好（那个要重启 ✓）。
// ⚠️ `deepseek` 这个选项名是历史遗留：它其实是**任意 OpenAI 兼容接口** ✓。

const TIER_META = [
    ["roleplay", "陪聊", "聊天 · 主动联系 · 每日回顾", "要人格一致、语气像人"],
    ["analysis", "硬核", "记忆抽取 · 印象归纳", "要听话、严格 JSON、不编造"],
    ["vision", "看图", "图片识别", "要多模态（能读图）"],
];

function tierRow(tier, title, tasks, need, config) {
    const row = document.createElement("div");
    row.className = "tier-row";

    const head = document.createElement("div");
    head.className = "tier-head";
    const name = document.createElement("strong");
    name.textContent = title;
    const detail = document.createElement("span");
    detail.className = "muted";
    detail.textContent = `${tasks} —— ${need}`;
    const badge = document.createElement("span");
    badge.className = `tier-badge${config.customized ? " custom" : ""}`;
    badge.textContent = config.customized ? "已自定义" : "沿用默认配置";
    head.append(name, badge, detail);
    row.append(head);

    const fields = {};

    const provider = document.createElement("select");
    for (const [value, label] of [
        ["deepseek", "云端（任意 OpenAI 兼容接口）"],
        ["ollama", "本地 Ollama"],
    ]) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        option.selected = value === config.provider;
        provider.append(option);
    }
    fields.provider = provider;

    for (const [field, placeholder] of [
        ["base_url", "接口地址（留空 = 沿用默认）"],
        ["api_key", "API Key"],
        ["model", "模型名"],
    ]) {
        const input = document.createElement("input");
        input.type = field === "api_key" ? "password" : "text";
        input.value = field === "api_key" ? "" : config[field] || "";
        input.placeholder =
            field === "api_key" && config.api_key_configured
                ? `已配置 ${config.api_key_hint}（留空 = 不改）`
                : placeholder;
        fields[field] = input;
    }

    const line = document.createElement("div");
    line.className = "tier-fields";
    line.append(fields.provider, fields.base_url, fields.api_key, fields.model);
    row.append(line);

    const actions = document.createElement("div");
    actions.className = "settings-actions";

    const save = document.createElement("button");
    save.type = "button";
    save.className = "ghost-button";
    save.textContent = "保存这一档";
    save.addEventListener("click", async () => {
        const payload = {
            provider: fields.provider.value,
            base_url: fields.base_url.value.trim(),
            model: fields.model.value.trim(),
        };
        // ⚠️ Key 空着**不传** —— 传空串会把它清掉 ✗（用户可能只想改模型）。
        const key = fields.api_key.value.trim();
        if (key) payload.api_key = key;

        try {
            await post("/settings", { tiers: { [tier]: payload } });
            showToast(`${title}档已保存。下一条消息就生效（不用重启）。`, 5000);
            await loadSettings();
        } catch (error) {
            showToast(error.message, 7000);
        }
    });

    const reset = document.createElement("button");
    reset.type = "button";
    reset.className = "ghost-button";
    reset.textContent = "恢复默认";
    reset.title = "清空这一档，回到沿用默认配置";
    reset.addEventListener("click", async () => {
        try {
            await post("/settings", {
                tiers: {
                    [tier]: { provider: "", base_url: "", api_key: "", model: "" },
                },
            });
            showToast(`${title}档已恢复默认。`, 5000);
            await loadSettings();
        } catch (error) {
            showToast(error.message, 7000);
        }
    });

    actions.append(save, reset);
    row.append(actions);
    return row;
}

function renderTiers(status) {
    const box = el("settings-tiers");
    if (!box) return;
    box.replaceChildren();

    const note = document.createElement("p");
    note.className = "muted";
    note.textContent =
        "按任务需要的能力分三档。留空 = 沿用左边那块「默认配置」；" +
        "想让某一档换别家，就把地址和 Key 填上。";
    box.append(note);

    const tiers = status.tiers || {};
    for (const [tier, title, tasks, need] of TIER_META) {
        box.append(tierRow(tier, title, tasks, need, tiers[tier] || {}));
    }
}

// ---------- 编辑人格 ----------
//
// **人格文件归你，通用规则归设计。** 所以这里只编辑人格。
//
// 它按文件修改时间缓存 → 保存之后**下一条消息就生效，不用重启** ✓。
// 保存前 `save_persona_text` 会留一份 `persona.md.bak` ✓（原设计不许
// 应用内编辑，理由正是"怕误覆盖"—— 备份满足那个目的之后才敢开这个口子）。

async function renderPersona() {
    const box = el("settings-persona");
    if (!box) return;
    box.replaceChildren();

    let state;
    try {
        state = await get("/persona");
    } catch (error) {
        showToast(error.message, 4000);
        return;
    }

    const label = document.createElement("p");
    label.className = "muted";
    label.textContent =
        `正在编辑「${state.active_display_name}」的设定 —— ` +
        "保存后下一条消息就生效（不用重启），旧版留一份 .bak。";
    box.append(label);

    const area = document.createElement("textarea");
    area.id = "settings-persona-text";
    area.value = state.content;
    area.spellcheck = false;
    box.append(area);

    const row = document.createElement("div");
    row.className = "settings-actions";

    const save = document.createElement("button");
    save.type = "button";
    save.className = "primary-button";
    save.textContent = "保存人格";
    save.addEventListener("click", async () => {
        if (area.value.trim() === state.content.trim()) {
            showToast("没有改动。", 3000);
            return;
        }
        try {
            await put("/persona/content", { content: area.value });
            showToast("已保存。下一条消息就用新的人格。", 5000);
            await renderPersona();
        } catch (error) {
            showToast(error.message, 7000);
        }
    });

    const discard = document.createElement("button");
    discard.type = "button";
    discard.className = "ghost-button";
    discard.textContent = "放弃改动";
    discard.addEventListener("click", () => renderPersona());

    row.append(save, discard);
    box.append(row);
}

// ---------- 外观 ----------
//
// 两个主题，切换即时生效 ✓（只改观感，不动任何功能 ✓）。
// 复用 `modeCard` —— 它长得正合适（一张瘦卡片 + 一个选中态 ✓）。

function renderTheme() {
    const box = el("settings-theme");
    if (!box) return;
    box.replaceChildren();

    const active = currentTheme();
    const row = document.createElement("div");
    row.className = "mode-row";

    for (const [name, title, hint] of THEMES) {
        row.append(
            modeCard({
                name: title,
                hint,
                active: name === active,
                onPick: () => {
                    applyTheme(name);
                    renderTheme();
                },
            })
        );
    }
    box.append(row);
}

// ---------- 访问密码 ----------
//
// ⚠️ 它保护的是**全部记忆**（包括"下载完整备份"那个按钮 ✓），所以：
//   · 保存时**后端会顺手把当前这台浏览器登录上** ✓（否则页面当场被自己拦成 401 ✗）
//   · **AIRI / 脚本** 用 `Authorization: Bearer <密码>` ✓（填它的 API Key 那一栏 ✓）
//   · 改密码 → 所有旧 Cookie 立刻失效 ✓（token 是无状态的 ✓）

async function submitPassword(value) {
    try {
        await post("/settings", { app_password: value });
        showToast(
            value ? "已启用访问密码，这台浏览器也登录好了。" : "已清除访问密码。",
            5000,
        );
        await loadSettings();
    } catch (error) {
        showToast(error.message, 7000);
    }
}

function renderPassword(status) {
    const box = el("settings-password");
    if (!box) return;
    box.replaceChildren();

    const state = document.createElement("p");
    state.className = "muted";
    state.textContent = status.password_enabled
        ? "✅ 已启用 —— 本机和手机打开都要先输密码，别的人即使在同一网络也进不来。"
        : "⚠️ 未设置 —— 任何能连到这台电脑的人都能看你的记忆，也能下载完整备份。";
    box.append(state);

    const row = document.createElement("div");
    row.className = "mode-picker";

    const input = document.createElement("input");
    input.type = "password";
    input.id = "settings-password-input";
    input.autocomplete = "new-password";
    input.placeholder = status.password_enabled
        ? "输入新密码（至少 6 位）"
        : "至少 6 位";
    row.append(input);

    const save = document.createElement("button");
    save.type = "button";
    save.className = "ghost-button";
    save.textContent = status.password_enabled ? "改密码" : "设密码";
    save.addEventListener("click", () => submitPassword(input.value));
    row.append(save);

    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "ghost-button";
    clear.textContent = "清除";
    clear.disabled = !status.password_enabled;
    clear.addEventListener("click", () => submitPassword(""));
    row.append(clear);

    box.append(row);

    const hint = document.createElement("p");
    hint.className = "muted";
    hint.textContent =
        "保存后立刻生效，不用重启。⚠️ 走的是明文 HTTP —— " +
        "别在校园网这类共享网络上开；手机用的话连自己的热点。";
    box.append(hint);
}

async function renderExtraction() {
    const pending = await get("/memory/extract/pending");
    el("extract-pending").textContent = pending.pending_messages;

    const { notice } = await get("/memory/extract/notice");
    const box = el("extract-notice");
    if (notice) {
        // 这不是调试信息，是**隐私披露**：
        // 你在界面上必须能看到"那些原话刚才离开过本机"。
        box.hidden = false;
        box.textContent =
            `⚠️ 上一次记忆抽取走了云端（${notice.at}）。` +
            `那些原本只该留在本机的原话被发出去了。原因：${notice.reason}。`;
    } else {
        box.hidden = true;
        box.textContent = "";
    }
}

// ---------- 你家的它：照片 / 选角 / 名字（07 §3 v1.4 / §12 差异 1） ----------
//
// ⚠️ 端点还没上线时**整块降级成一句说明**，一个按钮都不渲染 ——
//    宁可暂时看不到，也不给一个"点了没反应"的按钮（11 §6 的硬约束）。
//    A 把 `/pet/profile` 挂上之后，这里不用改任何一行就自动点亮。
async function renderPet() {
    const box = el("settings-pet");
    if (!box) return;
    box.replaceChildren();

    let profile;
    try {
        profile = await get("/pet/profile");
    } catch (error) {
        const note = document.createElement("p");
        note.className = "muted";
        note.textContent =
            `读不到宠物配置（${error.message}）。照片和选角要等后端补上 /pet/profile 才会出现。`;
        box.append(note);
        return;
    }

    // 1) 立绘三选一：192 档缩略图，点了立刻换（卡片收 pet:profile-changed 自己重读）
    const row = document.createElement("div");
    row.className = "mode-row";
    for (const preset of presetOptions()) {
        row.append(presetCard({
            key: preset.key,
            name: preset.name,
            active: preset.key === profile.preset_key,
            onPick: () => pickPreset(preset.key, profile.preset_key),
        }));
    }
    box.append(row);

    // 2) 名字：留空 = 用立绘自带的名字（后端按空串存，卡片回落到 PRESETS 里的名字）
    const nameRow = document.createElement("div");
    nameRow.className = "settings-row";
    const nameLabel = document.createElement("span");
    nameLabel.textContent = "名字";
    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.maxLength = PET_NAME_MAX;
    nameInput.value = typeof profile.display_name === "string" ? profile.display_name : "";
    nameInput.placeholder = "留空 = 用立绘自带的名字";
    const saveName = document.createElement("button");
    saveName.type = "button";
    saveName.className = "ghost-button";
    saveName.textContent = "改名";
    saveName.addEventListener("click", () => withBusy(saveName, "保存中…", async () => {
        await put("/pet/profile", { display_name: nameInput.value.trim() });
        document.dispatchEvent(new CustomEvent("pet:profile-changed"));
        showToast("名字已保存。", 3500);
    }));
    nameRow.append(nameLabel, nameInput, saveName);
    box.append(nameRow);

    // 3) 照片：48px 头像，**不替立绘**（08 §4 第 1 条）
    const photoRow = document.createElement("div");
    photoRow.className = "settings-actions";
    const hasPhoto = Boolean(profile.photo_url);

    if (hasPhoto) {
        const preview = document.createElement("img");
        preview.className = "pet-preset-thumb";
        preview.alt = "现在的照片";
        preview.src = profile.photo_url;
        preview.addEventListener("error", () => preview.remove());   // 文件没了就别显示破图
        photoRow.append(preview);
    }

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = PHOTO_ACCEPT;
    fileInput.id = "pet-photo-input";
    fileInput.hidden = true;

    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "ghost-button";
    pick.textContent = hasPhoto ? "换一张照片" : "选一张照片";
    pick.addEventListener("click", () => fileInput.click());

    fileInput.addEventListener("change", async () => {
        const file = fileInput.files?.[0];
        fileInput.value = "";        // 同一张图再选一次也要能触发 change
        if (!file) return;
        await withBusy(pick, "正在处理…", async () => {
            await uploadPetPhoto(file);
            document.dispatchEvent(new CustomEvent("pet:profile-changed"));
            showToast("照片换好了 —— 今天页卡片左上角就是它。", 4500);
            await renderPet();
        });
    });

    photoRow.append(pick, fileInput);

    if (hasPhoto) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ghost-button";
        remove.textContent = "去掉照片";
        remove.addEventListener("click", () => withBusy(remove, "正在去掉…", async () => {
            await deletePetPhoto();
            document.dispatchEvent(new CustomEvent("pet:profile-changed"));
            showToast("照片去掉了，立绘没动。", 4000);
            await renderPet();
        }));
        photoRow.append(remove);
    }

    box.append(photoRow);

    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = "照片只存在这台电脑上，不会上传到任何服务器。卡片上只当 48px 头像，立绘照旧。";
    box.append(note);
}

async function pickPreset(key, currentKey) {
    if (key === currentKey) {
        showToast("现在就是它。", 3000);
        return;
    }
    try {
        await put("/pet/profile", { preset_key: key });
        document.dispatchEvent(new CustomEvent("pet:profile-changed"));
        showToast("换好了 —— 卡片上的立绘已经跟着换了。", 4000);
        await renderPet();
    } catch (error) {
        showToast(error.message, 6000);
    }
}

export async function loadSettings() {
    try {
        const status = await get("/settings");
        renderStatus(status);
        renderTiers(status);
        renderMode(status);
        renderPassword(status);
        renderTheme();
        await renderPet();
        await renderPersona();
        await renderExtraction();

        if (!("local_only" in status)) {
            // 后端还是旧版本：模式开关会保存失败，而那句报错
            // （"没有要保存的内容"）完全指不出真正的原因。
            // 直接把原因说出来，省掉一轮排查。
            showToast(
                "后端还是旧版本，运行模式开关暂时无效 —— 请重启后端。",
                8000,
            );
        }
    } catch (error) {
        showToast(error.message, 3800);
    }
}

function bindSettings() {
    el("settings-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const apiKey = el("settings-api-key").value.trim();
        const model = el("settings-model").value;

        try {
            const status = await post("/settings", {
                api_key: apiKey || null,
                model: model || null,
            });
            // 提交后立刻清空输入框：Key 不应该停留在 DOM 里
            el("settings-api-key").value = "";
            renderStatus(status);
            showToast("已写入 .env，并立即生效（不用重启）", 4000);
        } catch (error) {
            showToast(error.message, 6000);
        }
    });

    el("settings-test").addEventListener("click", async () => {
        const box = el("settings-test-result");
        box.hidden = false;
        box.classList.remove("ready");
        box.textContent = "正在发一次最小请求…";

        try {
            const result = await post("/settings/test", {});
            if (result.ok) {
                box.textContent = `连通正常 · 模型 ${result.model} · 他回了一句「${result.reply}」`;
                box.classList.add("ready");
            } else {
                // 把原始报错贴出来 —— "模型不存在"这类信息只在这里看得到
                box.textContent = `失败：${result.detail}`;
            }
        } catch (error) {
            box.textContent = error.message;
        }
    });

    el("import-now").addEventListener("click", async () => {
        const box = el("import-text");
        if (!box.value.trim()) {
            showToast("先贴一份清单进来（每行一条）。", 3000);
            return;
        }
        try {
            const result = await post("/memory/import", { text: box.value });
            box.value = "";
            showToast(
                `已导入 ${result.imported_lines} 条 —— 点「现在抽取」它就会变成事实。`,
                7000,
            );
            await loadSettings();
        } catch (error) {
            showToast(error.message, 7000);
        }
    });

    el("extract-now").addEventListener("click", async () => {
        const box = el("extract-result");
        box.hidden = false;
        box.textContent = "正在抽取…本地模型可能要等一会儿。";

        try {
            const result = await post("/memory/extract", { limit: 10 });
            const where = result.went_to_cloud ? "云端（回退了）" : "本地";
            let text =
                `检查 ${result.checked_messages} 条 · 新增 ${result.created_observations} 条观察` +
                ` · 因核不到出处丢掉 ${result.dropped_without_source} 条 · 走的是${where}`;

            if (result.suggested_tags > 0) {
                text +=
                    `\n\nTA 建议了 ${result.suggested_tags} 个新标签。` +
                    "匹不上现有清单时 TA **不硬塞**，只提建议 —— 去「关于TA」页批准或拒绝。";
            }

            if (result.checked_messages > 0 && result.created_observations === 0) {
                // "0 条"太容易被当成"坏了"。说清楚它为什么是 0。
                text +=
                    "\n\n没有值得记的事实 —— 问句、寒暄、以及「你喜欢我吗」这类对你的提问" +
                    "都不会变成记忆。这是故意的：宁缺毋滥，编一条比少记一条糟得多。\n" +
                    "想看到它工作，说一件具体的事（例如「今天背了两小时单词」）再抽一次。";
            }
            box.textContent = text;
            await renderExtraction();
        } catch (error) {
            box.textContent = error.message;
        }
    });

    el("impression-now").addEventListener("click", async () => {
        const box = el("impression-result");
        box.hidden = false;
        box.textContent = "正在归纳…";

        try {
            const result = await post("/memory/impression-generate", {});
            if (result.detail) {
                // 三条路都要看得见。尤其「补同方向证据」——
                // 它**故意不新建判断**（R6），不说明会让人以为没生效。
                box.textContent = `${result.detail}。`;
            } else if (result.generated > 0) {
                box.textContent = `归纳出 ${result.generated} 条判断。去「关于TA」页看它带着哪些依据。`;
            } else {
                // 说清**为什么**没做 —— 否则用户只会觉得"坏了"
                box.textContent = result.skipped_reason || "这次没有可归纳的内容。";
            }
        } catch (error) {
            box.textContent = error.message;
        }
    });
}

export function initSettings() {
    bindSettings();
}
