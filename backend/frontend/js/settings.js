import { get, post, put } from "./api.js";
import { THEMES, applyTheme, currentTheme } from "./theme.js";
import { showDialog, showToast } from "./utils.js";
// 照片上传 / 删除走 pet.js：**绝不能**用 api.js 的 post(path, body)（它强制 JSON，
// 会把 multipart 的 boundary 写死 → 后端 400，见 07 §12 差异 1 第 2 条）。
import { deletePetPhoto, presetOptions, presetThumbUrl, uploadPetPhoto } from "./pet.js";
// ---------- 你家的它：照片 / 选角 / 名字（07 §3 v1.5 / §12 差异 1） ----------
//
// ⚠️ 2026-12-09：照片**不再只是 48px 头像**，它就是卡片上的形象（`08` §3.1）。
//
// ⚠️ 三种格式之外一律不收：gif / svg 不是"再小一点就能用"，
//    而是**会动 / 会带脚本**的东西 —— 在 `accept` 这一步就挡住（08 §4 第 2 条）。
const PHOTO_ACCEPT = "image/jpeg,image/png,image/webp";

// 名字上限：卡片那一行放得下的字数，超了会在 .pet-meta 里折行（07 §3）。
const PET_NAME_MAX = 12;

// 性格上限：与后端 `PERSONALITY_TEXT_MAX`（`app/schemas/pet_profile.py`）**同值** ——
// 两边不同的话，用户在输入框里能打满 200 字、保存却 422 ✗（而且是保存之后才知道）。
const PET_TRAIT_MAX = 200;

// 常见宠物性格，只作 **datalist 输入建议**，不是枚举：用户想写什么就写什么（后端只限长度）。
// ⚠️ 别把它做成"三选一"—— 预设立绘的性格才是固定的（温柔 / 活泼 / 严格，`01` §2.1）。
const PET_TRAIT_HINTS = ["温柔黏人", "活泼好动", "高冷傲娇", "憨憨贪吃", "胆小怕生", "独立话少"];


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
        value.textContent = provider === "legacy_removed"
            ? "需修复旧配置"
            : "OpenAI 兼容服务";
        row.append(name, value);
        routing.appendChild(row);
    }

    el("settings-env-path").textContent = status.env_path;
    renderConfigurationWarnings(status);
}

function renderConfigurationWarnings(status) {
    const box = el("settings-config-warning");
    if (!box) return;
    const warnings = status.configuration_warnings || [];
    box.replaceChildren();
    box.hidden = warnings.length === 0;
    for (const warning of warnings) {
        const line = document.createElement("p");
        line.textContent = warning;
        box.append(line);
    }
    if (warnings.length) {
        const hint = document.createElement("p");
        hint.textContent = "请从 backend/.env 删除 LLM_LOCAL_ONLY、OLLAMA_* 和值为 ollama 的 LLM_*_PROVIDER 旧配置；再为 roleplay、analysis、vision 三档保存当前 OpenAI 兼容服务配置。";
        box.append(hint);
    }
}

// ---------- 三档模型（陪聊 / 硬核 / 看图） ----------
//
// 用户要求：把任务按"需要什么能力"分开，自己在界面上填模型。
//   · 陪聊 → 要人格一致、语气像人
//   · 硬核 → 要听话、严格 JSON、不编造（不变量 5 靠它）
//   · 看图 → 要多模态
//
// ⚠️ 字段**留空就沿用左边那块「默认配置」** —— 所以不动它也完全正确 ✓。
// 档里的配置改完不用重启；每档都使用 OpenAI 兼容接口。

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

    const provider = document.createElement("span");
    provider.className = "tier-provider-label muted";
    provider.textContent = config.provider === "ollama"
        ? "旧配置：Ollama 已移除（保存此档可修复）"
        : "OpenAI 兼容服务";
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
            provider: "deepseek",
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

// ---------- 通用卡片：`.mode-card` 那一块（外观 / 今后任何"二选一"都用它） ----------

/**
 * 「一张卡 + 名字 + 一行说明 + 点它就选它」—— 外观用的就是它 ✓。
 *
 * ⚠️ **2026-12-08 补回**：这个定义在一次"清理基线"里被整段删掉了，
 *    而 `renderTheme()` 还在调它 ✗ → 打开设置页时抛 `ReferenceError` →
 *    `loadSettings()` 的 try/catch 接住 → **排在它后面的三块面板一行都没跑** ✗
 *    （`renderPersona()` / `renderExtraction()` / `renderPet()`）。
 *
 *    真机表现：设置页「外观」「你家的它」两块**空壳**、一个按钮都没有，
 *    只有控制台才看得到 `modeCard is not defined` —— 正是
 *    `tests/test_frontend_contracts.py` 第 9 组要盯的那一类静默失效 ✓。
 */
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

// ---------- 外观 ----------
//
// 两个主题，切换即时生效 ✓（只改观感，不动任何功能 ✓）。
// 复用通用卡片组件显示主题选项。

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
//   · **脚本 / API 客户端** 用 `Authorization: Bearer <密码>`。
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
        ? "已启用访问密码，打开 Life AI 前需要先验证。"
        : "尚未设置访问密码，建议只在可信的私人网络中使用。";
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
        "保存后立即生效。请避免在公共或不可信的共享网络中开放访问。";
    box.append(hint);
}

async function renderExtraction() {
    const pending = await get("/memory/extract/pending");
    el("extract-pending").textContent = pending.pending_messages;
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


// ---------- 你家的它：照片 / 选角 / 名字（07 §3 v1.5 / §12 差异 1） ----------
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
        note.textContent = "暂时无法读取伙伴设置，请稍后刷新重试。";
        box.append(note);
        return;
    }

    // 有照片 = 卡片上显示的是**照片本身**（07 §3 v1.5）。这一个开关决定下面三件事：
    // 备用立绘那句提示、性格输入框出不出、照片行的按钮文案。
    const hasPhoto = Boolean(profile.photo_url);

    // ⚠️ 有照片时卡片上显示的是**照片本身**：下面三张只是备用立绘。
    //    不写这句的话，用户点完三选一会觉得"没反应"（立绘被照片盖着，看不出来）。
    if (hasPhoto) {
        const hint = document.createElement("p");
        hint.className = "muted";
        hint.textContent =
            "现在卡片上用的是你自己的照片（四种状态看照片旁那句气泡）。" +
            "下面三张是备用立绘 —— 想切回立绘，先点「去掉照片」。";
        box.append(hint);
    }

    // 1) 立绘三选一：192 档缩略图，点了立刻换（卡片收 pet:profile-changed 自己重读）
    const row = document.createElement("div");
    row.className = "mode-row";
    for (const preset of presetOptions()) {
        row.append(presetCard({
            key: preset.key,
            name: preset.name,
            active: preset.key === profile.preset_key,
            onPick: () => pickPreset(preset.key, profile.preset_key, Boolean(profile.photo_url)),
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

    // 2.5) 性格：**只在用自己照片时出现**（2026-12-09 用户要求，`07` §3 v1.6）
    //
    //     为什么预设立绘没有这一栏：三只立绘的性格是**固定的**（温柔 / 活泼 / 严格，
    //     `01` §2.1，`personality_key` 由 `preset_key` 反查、不许交叉组合）。
    //     换成自己的照片之后，"它是什么性格"只有你知道 —— 所以这里让用户自己打字。
    //
    //     ⚠️ 这句话**只用于展示**（卡片气泡右上角的小角标），
    //        不发给任何模型、不改写 `personality_key`、也不影响聊天里她的人格。
    if (hasPhoto) {
        const traitRow = document.createElement("div");
        traitRow.className = "settings-row";

        const traitLabel = document.createElement("span");
        traitLabel.textContent = "性格";

        const traitInput = document.createElement("input");
        traitInput.type = "text";
        traitInput.maxLength = PET_TRAIT_MAX;
        traitInput.value = typeof profile.personality_text === "string" ? profile.personality_text : "";
        traitInput.placeholder = "例如：高冷、贪吃、只黏我一个人";
        // datalist 只是"要不要参考一下"的建议，输入框里写什么都行（后端限 200 字）
        traitInput.setAttribute("list", "pet-trait-options");

        const traitOptions = document.createElement("datalist");
        traitOptions.id = "pet-trait-options";
        for (const hint of PET_TRAIT_HINTS) traitOptions.append(new Option(hint, hint));

        const saveTrait = document.createElement("button");
        saveTrait.type = "button";
        saveTrait.className = "ghost-button";
        saveTrait.textContent = "保存性格";
        saveTrait.addEventListener("click", () => withBusy(saveTrait, "保存中…", async () => {
            const value = traitInput.value.trim();
            await put("/pet/profile", { personality_text: value });
            // 卡片重读一次配置（不新开本地状态位）：角标就是这一次读出来的
            document.dispatchEvent(new CustomEvent("pet:profile-changed"));
            showToast(
                value ? "性格记下了 —— 卡片上气泡右上角会多一个小角标。" : "性格清掉了。",
                4000,
            );
            await renderPet();
        }));

        traitRow.append(traitLabel, traitInput, saveTrait, traitOptions);
        box.append(traitRow);

        const traitNote = document.createElement("p");
        traitNote.className = "muted";
        traitNote.textContent =
            "这句话只用来标在卡片上，不会发给任何模型，也不改变聊天里她的人格；留空 = 不显示。";
        box.append(traitNote);
    }

    // 3) 照片：**替掉立绘**，照片就是卡片上的形象（07 §3 v1.5 / 08 §3.1）
    const photoRow = document.createElement("div");
    photoRow.className = "settings-actions";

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
            showToast("照片换好了 —— 今天页卡片上就是它。", 4500);
            await renderPet();
        });
    });

    photoRow.append(pick, fileInput);

    if (hasPhoto) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "ghost-button";
        remove.textContent = "去掉照片";
        remove.addEventListener("click", async () => {
            const answer = await showDialog({
                title: "移除桌宠照片？",
                body: "照片文件会从本机删除，桌宠会恢复为预设立绘。这个操作不能撤销。",
                options: [{ value: "remove", label: "移除照片", danger: true }],
            });
            if (!answer || answer.value !== "remove") return;
            await withBusy(remove, "正在去掉…", async () => {
            await deletePetPhoto();
            document.dispatchEvent(new CustomEvent("pet:profile-changed"));
            showToast("照片去掉了，立绘回来了。", 4000);
            await renderPet();
            });
        });
        photoRow.append(remove);
    }

    box.append(photoRow);

    const note = document.createElement("p");
    note.className = "muted";
    note.textContent =
        "照片只保存在这台设备，不会发送给 AI 服务。使用照片时，它会成为伙伴形象；移除后即可恢复立绘。" +
        (hasPhoto ? "" : "上传照片后，也可以为伙伴写一句性格描述。");
    box.append(note);
}

async function pickPreset(key, currentKey, hasPhoto = false) {
    if (key === currentKey) {
        showToast("现在就是它。", 3000);
        return;
    }
    try {
        await put("/pet/profile", { preset_key: key });
        document.dispatchEvent(new CustomEvent("pet:profile-changed"));
        showToast(
            hasPhoto
                ? "立绘记下了 —— 现在还显示照片，点「去掉照片」就会换成它。"
                : "换好了 —— 卡片上的立绘已经跟着换了。",
            4500,
        );
        await renderPet();
    } catch (error) {
        showToast(error.message, 6000);
    }
}


/**
 * 一块面板挂了**不该拖累别人**，而且必须**说出来**（静默空白是最难查的那一类 ✓）。
 *
 * ⚠️ 事出有因（2026-12-08 真机）：`renderTheme()` 调了一个被删掉的辅助函数 →
 *    抛 `ReferenceError` → 被 `loadSettings()` 那一个大 try 接住 →
 *    **排在它后面的 `renderPersona()` / `renderExtraction()` / `renderPet()` 一行都没跑** ✗，
 *    页面上只是「外观」「你家的它」两块空壳，控制台之外没有任何线索 ✓。
 */
async function renderPanel(title, render) {
    try {
        await render();
    } catch (error) {
        showToast(`「${title}」这块没读出来：${error.message}`, 6000);
    }
}

export async function loadSettings() {
    let status;
    try {
        status = await get("/settings");
    } catch (error) {
        showToast(error.message, 3800);
        return;
    }

    // 这三块是设置页的主干：读不到就当场报错，不替它兜底 ✓
    renderStatus(status);
    renderTiers(status);
    renderPassword(status);

    // 这四块互相独立：任何一块挂了只影响它自己 ✓
    await renderPanel("外观", renderTheme);
    await renderPanel("TA 是谁", renderPersona);
    await renderPanel("记忆抽取", renderExtraction);
    await renderPanel("你家的它", renderPet);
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
        box.textContent = "正在抽取…";

        try {
            const result = await post("/memory/extract", { limit: 10 });
            let text =
                `检查 ${result.checked_messages} 条 · 新增 ${result.created_observations} 条观察` +
                ` · 因核不到出处丢掉 ${result.dropped_without_source} 条`;
            if (result.model) text += ` · 使用模型 ${result.model}`;

            if (result.suggested_tags > 0) {
                text +=
                    `\n\nTA 建议了 ${result.suggested_tags} 个新标签。` +
                    "匹不上现有清单时，糯米只会提出建议 —— 你可以到「我的记忆」页决定是否采用。";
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
                box.textContent = `整理出 ${result.generated} 条理解。可以到「我的记忆」页查看依据。`;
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
