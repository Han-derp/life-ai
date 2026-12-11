/**
 * 桌宠形象卡（挂在「今天」页顶部）。
 *
 * 规格来源（照抄，不要在这里发明第二个口径）：
 *   docs/mascot/07-前端交接单.md   DOM / 资源 URL / 状态 / 降级 / 文案
 *   docs/mascot/06-状态与切换规则.md   判定顺序（1→5）与去抖（4 个常量）
 *   docs/mascot/05-资源规范.md     尺寸 / 呼吸节拍 / 三级降级
 *
 * 三件容易做错的：
 *   1. 动画挂在 .pet-figure 上，**不挂 img** —— 换 `src` 时容器不重排，相位不跳（05 §6.1）
 *   2. `done` 是**事件**，不是状态：光等轮询永远等不到（06 §1.1 第 1 条）
 *   3. 请求失败 → 保持当前那张图 + 标签变灰，**不回退成 idle**（05 §8.5）
 *
 * ⚠️ 这里不 import today.js / settings.js（无打包，靠原生 ES module，红线 5）；
 *    与今天页只通过 `document` 上的两个事件通信：`pet:done`（刚完成，带语义）/
 *    `pet:facts-changed`（事实可能变了，只让缓存失效）—— 06 §2.1 / §2.1.1。
 */
import { get } from "./api.js";

// 12 个资源 URL 写成常量表（07 §4.2）。
// 运行时**不** fetch manifest.json —— 它在 docs/ 下，不在静态根里。
const ART = {
    nuomi: { idle: "nuomi_idle_0", focus: "nuomi_focus_0", done: "nuomi_done_0", rest: "nuomi_rest_0" },
    tiaotiao: { idle: "tiaotiao_idle_0", focus: "tiaotiao_focus_0", done: "tiaotiao_done_0", rest: "tiaotiao_rest_0" },
    xiaodeng: { idle: "xiaodeng_idle_0", focus: "xiaodeng_focus_0", done: "xiaodeng_done_0", rest: "xiaodeng_rest_0" },
};

// 四态的唯一来源（05 §1）。预载与预探测都读它，别在第二个地方再列一遍。
const STATES = ["idle", "focus", "done", "rest"];

// 名字来自 manifest 的 display_name；key 是 **preset_key**（不是 personality_key）
const PRESETS = {
    nuomi: { name: "糯米" },
    tiaotiao: { name: "跳跳" },
    xiaodeng: { name: "小灯" },
};

// 卡上标签（07 §8）。`paused` / `in_schedule` 也落在 focus：只换标签不换图（06 §2.2）。
const LABELS = { idle: "待机中", focus: "在陪你专注", done: "刚完成", rest: "休息一下" };

// 状态气泡（07 §3 v1.5）：照片不会换姿势，四态就靠这句话说清。
// ⚠️ 只在「照片当形象」时显示 —— 用预设立绘的用户看不到它（立绘本身就有四态）。
const SAY = {
    idle: "待机中，我在这儿等你回来呀",
    done: "刚陪你走完一轮，辛苦了，歇口气吧",
    rest: "夜深啦，要早点睡哦",
};

/**
 * 气泡里的那一句。`focus` 要多一个"还剩几分钟"—— 数字来自番茄的**原始事实**
 * （`planned_minutes` / `focus_seconds`），不是缓存里存好的结论（红线 3）。
 */
function sayText(state) {
    if (state === "focus") {
        const minutes = remainingMinutes();
        return minutes === null
            ? "我陪着你专注，加油"
            : `我陪着你专注，还剩 ${minutes} 分钟，加油`;
    }
    return SAY[state] ?? SAY.idle;
}

// 去抖四个值：**各只出现一处**，要调只改这里，不改判定顺序（06 §4）
const POLL_MS = 5000;
const MIN_HOLD_MS = 3000;
const SWITCH_GAP_MS = 3000;
// `done` 窗口 **10 秒**：A 2026-12-08 书面定 `just_completed` = 10 秒，本地窗口对齐同一值
// —— 两套口径同窗，`/pet/appearance` 上线后 8–10 秒那一段不会一边说 done、一边说 idle。
// 原值 8 秒（06 §2.1 第 3 周定稿）。要回退只改这一处，判定顺序不动。
const DONE_WINDOW_MS = 10000;

// 两个事实端点 60 秒缓存：5 秒轮询的是"缓存里的结论"，不是网络（06 §6）
const FACTS_TTL_MS = 60000;
const MOOD_REFRESH_MS = 300000;

// 夜间窗口只出现在这一处（06 §5）
const REST_WINDOW = { startHour: 23, endHour: 6 };

// A 的 `GET /pet/appearance` **还没上线**（`api/v1/pet.py` 只有 `/state`）。
// 上线后把这里改成 "/pet/appearance" 即可：下面的映射表与 rest 叠加规则都已按
// 06 §2.2 / §5 的现行口径写好，不用返工。
const APPEARANCE_URL = null;

// 照片（07 §3 v1.5 / 08 §3.1）：有照片时**它就是卡片上的形象**（`.pet-art` 的 src）——
// 但仍不参与状态、不参与选角、不发给任何模型；四态由 `.pet-say` 气泡说清。
// A 的 `GET/PUT /pet/profile` 与 `POST/DELETE /pet/profile/photo` 若还没上线，
// 下面几处请求全部走 catch：卡片行为与 v1.3 完全一致（只显示立绘、不留空框）。
const PROFILE_URL = "/pet/profile";
const PHOTO_URL = "/pet/profile/photo";
const PHOTO_MAX_EDGE = 1024;              // 08 §4 第 1 条：长边 ≤1024
const PHOTO_MAX_BYTES = 300 * 1024;       // 11 W4-5 判据：发出去 ≤300KB

// A 的 current_state → 视觉 4 态。只允许"多对一"，未知值保持当前图（06 §2.2）。
const STATE_TO_VISUAL = {
    idle: "idle",
    focusing: "focus",
    paused: "focus",
    in_schedule: "focus",
    just_completed: "done",
};

let ui = null;
let presetKey = "nuomi";
let remoteState = null;
let photoUrl = null;                 // 上一次成功显示的 photo_url（避免每轮轮询重设 src）
let photoAsArt = false;              // 有照片 = 它**就是**卡片上的形象（07 §3 v1.5）
let traitText = "";                  // 用户自填的性格（personality_text，v1.6）—— 只做展示

// 事实缓存：只存"有没有在专注"，不存状态本身 —— 状态永远是算出来的（红线 3）。
// 番茄的 `plannedMinutes` / `focusSeconds` 也**只存原始数字**：气泡里那句
// "还剩 12 分钟"由 `remainingMinutes()` 现算，缓存里不放"还剩几分钟"这个结论。
let facts = {
    pomodoro: false,
    ongoing: false,
    plannedMinutes: null,
    focusSeconds: 0,
    paused: false,
    at: Number.NEGATIVE_INFINITY,
};
let stale = false;

// 展示 / 切换计时全用 performance.now()：单调，不受用户改系统时间影响
let current = "idle";
let shownAt = 0;
let lastSwitchAt = Number.NEGATIVE_INFINITY;
let pendingTimer = 0;
let doneAt = null;
let inFlight = false;
let queuedForce = false;
let visible = true;

/* ---------- 1. 事实：两个端点 + 60 秒缓存（06 §1） ---------- */

async function loadFacts(force) {
    if (!force && Date.now() - facts.at < FACTS_TTL_MS) return true;
    try {
        const [session, schedule] = await Promise.all([
            get("/pomodoro/current"),
            get("/schedule/today"),
        ]);
        facts = {
            pomodoro: Boolean(session),
            // 只看 `time_status === "ongoing"`；没有 end_at 的日程永远不会 ongoing
            ongoing: Array.isArray(schedule) && schedule.some((item) => item.time_status === "ongoing"),
            plannedMinutes: session?.planned_minutes ?? null,
            focusSeconds: session?.focus_seconds ?? 0,
            paused: Boolean(session?.paused),
            at: Date.now(),
        };
        return true;
    } catch (error) {
        // **不写缓存**：把时间戳清掉，下一轮就重试；同时由调用方保持当前状态（05 §8.5）。
        // 否则 60 秒内都会"命中旧缓存"，标签的灰色会在没成功过的情况下被摘掉。
        facts.at = Number.NEGATIVE_INFINITY;
        console.debug("[pet] 状态事实拉取失败，保持当前状态", error);
        return false;
    }
}

/**
 * 气泡里那句「还剩 N 分钟」的数字，**现算**（缓存只存后端原始数字）。
 * 与 `today.js` 的秒表同一口径：`planned_minutes * 60 - (focus_seconds + 已过秒数)`，
 * 暂停时秒表停住，只认后端给的 `focus_seconds`。
 * 返回 null = 没有番茄（此时气泡根本不会走到 focus 分支）。
 */
function remainingMinutes() {
    if (!facts.pomodoro || facts.plannedMinutes === null) return null;
    const planned = facts.plannedMinutes * 60;
    const elapsed = facts.focusSeconds + (facts.paused ? 0 : (Date.now() - facts.at) / 1000);
    // 后端不会自动结束超时的番茄（06 §3 第 2 条）：到点后别显示"还剩 0 分钟"
    return Math.max(1, Math.ceil((planned - elapsed) / 60));
}

// 只有 APPEARANCE_URL 非空时才会真的发请求；现在恒为 null（端点不存在）。
async function loadAppearance() {
    if (!APPEARANCE_URL) return;
    try {
        const data = await get(APPEARANCE_URL);
        remoteState = data?.current_state ?? null;
    } catch (error) {
        remoteState = null;
        console.debug("[pet] /pet/appearance 不可用，回落到本地现算", error);
    }
}

function nightNow() {
    const hour = new Date().getHours();
    return hour >= REST_WINDOW.startHour || hour < REST_WINDOW.endHour;
}

/**
 * 判定顺序**不能改**（06 §2 / 07 §5.1）：focus → focus → done → rest → idle。
 * 返回 null 表示"这次算不出可信结果"，调用方保持当前图。
 */
function computeState() {
    if (remoteState) {
        const visual = STATE_TO_VISUAL[remoteState];
        // 未知值 → 不猜、不默认 idle（06 §2.2 硬规矩 2）
        if (!visual) return null;
        // 接口枚举里**没有 rest**：只在 idle 时才叠加本地夜间窗口（06 §5 现行口径 ②）
        return visual === "idle" && nightNow() ? "rest" : visual;
    }
    if (facts.pomodoro) return "focus";
    if (facts.ongoing) return "focus";
    if (doneAt !== null && performance.now() - doneAt < DONE_WINDOW_MS) return "done";
    if (nightNow()) return "rest";
    return "idle";
}

/* ---------- 2. 去抖：最短停留 + 切换间隔（06 §4） ---------- */

function switchTo(next) {
    if (next === current) return;
    current = next;
    shownAt = performance.now();
    lastSwitchAt = shownAt;
    render();
}

/**
 * `immediate` 只跳过"最短停留"（用户刚点完就要反馈），
 * 仍受"切换间隔 ≥3 秒"约束（06 §2.1 表最后两行）。
 */
function planSwitch(next, { immediate = false } = {}) {
    if (!next || next === current) return;
    const now = performance.now();
    const earliest = Math.max(
        immediate ? 0 : shownAt + MIN_HOLD_MS,
        lastSwitchAt + SWITCH_GAP_MS,
    );
    if (now >= earliest) {
        switchTo(next);
        return;
    }
    // 被去抖挡住：到点**重算一次**再切，别把已经过期的结论硬贴上去
    //（done 的 8 秒窗口尤其经不起这一下）
    clearTimeout(pendingTimer);
    pendingTimer = setTimeout(() => {
        const latest = computeState();
        if (latest === next) switchTo(latest);
    }, earliest - now);
}

/* ---------- 3. 渲染：只改 src / dataset / 文本，不重建节点（07 §3 第 4 条） ---------- */

function render() {
    if (!ui) return;
    ui.figure.dataset.state = current;
    ui.state.dataset.state = current;
    ui.state.textContent = LABELS[current] ?? LABELS.idle;
    renderSay();
    void syncArt(current);
}

const artCache = new Map();

function artUrl(state, ext) {
    return `/assets/pets/${presetKey}/${ART[presetKey][state]}_384.${ext}`;
}

function probe(url) {
    return new Promise((resolve) => {
        const image = new Image();
        image.onload = () => {
            // onload 只代表"能显示"：再等 decode() 才是"解码完成"。
            // 不等它的后果是换 `src` 的那一帧可能空白（05 §8.1 第 2 条 / §8.2）。
            if (typeof image.decode === "function") {
                image.decode().then(() => resolve(true), () => resolve(true));
            } else {
                resolve(true);
            }
        };
        image.onerror = () => resolve(false);
        image.src = url;
    });
}

// 三级链的前两级（05 §8.4）：webp → png；都失败才进 .is-fallback
async function resolveArt(state) {
    const key = `${presetKey}:${state}`;
    if (artCache.has(key)) return artCache.get(key);
    for (const ext of ["webp", "png"]) {
        const url = artUrl(state, ext);
        if (await probe(url)) {
            artCache.set(key, url);
            return url;
        }
    }
    artCache.set(key, null);
    return null;
}

async function syncArt(state) {
    // 照片当形象时 `.pet-art` 的 src 归 `applyPhoto()` 管：这里必须让位，
    // 否则 5 秒一轮的轮询会把照片换回预设立绘（用户看到的就是"照片闪一下又没了"）。
    if (photoAsArt) return;
    const url = await resolveArt(state);
    if (!ui || state !== current) return;   // 期间又切了，别把旧图贴上去
    if (!url) {
        // 第 3 级：灰底 + 名字首字，**绝不显示浏览器破图图标**（07 §7）
        ui.figure.classList.add("is-fallback");
        ui.art.hidden = true;
        return;
    }
    ui.figure.classList.remove("is-fallback");
    ui.art.hidden = false;
    if (ui.art.getAttribute("src") !== url) ui.art.src = url;
}

// 预载 4 态（05 §8.1）：进页面就把 4 个状态的探测跑完，切过去直接命中 artCache，
// 不会"切的那一帧才发现 404 / 才开始解码"。
// 素材没到位时这 8 个请求全是 404 —— 预期内（10 §2 W3-2），降级仍走 .is-fallback。
async function preloadArt() {
    await Promise.all(STATES.map((state) => resolveArt(state)));
}

/* ---------- 3.5 照片：它就是卡片上的形象（07 §3 v1.5 / 08 §3.1） ----------
 *
 * ⚠️ 2026-12-09 起口径变了：有照片时 `.pet-art` 的 src **直接换成 `photo_url`** ——
 *    用户自己那只站到立绘的位置上，不再只是 48px 小头像。
 *
 * 为什么当初不敢换、现在又换了：照片没有四种姿势 ⇒ 四态**看不见了** ✗。
 * 所以换的同时必须补 `.pet-say` 那句状态气泡（在 `.pet-meta` 里），
 * 否则「在专注」和「待机」在照片上一模一样 —— 只能靠猜。
 *
 * 仍然不变的三条（08 §4）：
 *   1. 照片**不参与状态判定、不参与选角** —— `preset_key` 只由设置页三选一决定；
 *   2. 照片**不发给任何模型** —— 这里只有 `<img src>`，没有任何 base64；
 *   3. 去掉照片就回立绘 —— 摘掉 `.pet-figure.is-photo`，再走 webp → png → 灰底三级链。
 *
 * ⚠️ 2026-12-09 补第 4 条（v1.6）：性格（`personality_text`）是**用户自己打的字**，
 *    不是从照片里"认"出来的 —— 这里不做品种 / 情绪 / 性格识别，一个字节都不分析（`08` §2）。
 *
 * ⚠️ `GET /pet/profile` 与 `POST/DELETE /pet/profile/photo` 是 **A** 的端点（11 §5）。
 *   还没上线时这里必然 404 —— 所以失败只打一条 `console.debug`，卡片保持预设立绘，
 *   **不出现空框、不出现破图图标、不出现死按钮**。
 */

/** 有照片 → 照片当形象 + 气泡；没照片 → 回预设立绘（三级降级照旧）。 */
function applyPhoto(url) {
    if (!ui) return;

    const next = typeof url === "string" ? url.trim() : "";
    if (next === photoUrl) return;      // 轮询里反复设同一个 src 会重新解码

    photoUrl = next;
    setPhotoAsArt(Boolean(next));
}

function setPhotoAsArt(enabled) {
    photoAsArt = enabled;
    ui.figure.classList.toggle("is-photo", enabled);

    // 48px 小头像**停用**：照片已经是形象本身，再显示一张就是同一个东西放两遍。
    // 元素留着不删 —— 删 DOM 要同步改契约测试与 `07` §3。
    if (ui.photo) {
        ui.photo.hidden = true;
        ui.photo.removeAttribute("src");
    }
    ui.meta?.classList.remove("has-photo");

    if (!enabled) {
        void syncArt(current);          // 回立绘：仍走 webp → png → 灰底三级链
        renderSay();
        return;
    }

    ui.figure.classList.remove("is-fallback");
    ui.art.hidden = false;
    if (ui.art.getAttribute("src") !== photoUrl) ui.art.src = photoUrl;
    renderSay();
}

function renderSay() {
    if (!ui?.say) return;

    // 用预设立绘的用户：立绘本身就有四态，这句话是多余的 → 保持 hidden（与 v1.4 一致）
    if (!photoAsArt) {
        ui.say.hidden = true;
        if (ui.say.textContent) ui.say.textContent = "";
        clearTrait();
        return;
    }

    const text = sayText(current);
    if (ui.say.textContent !== text) ui.say.textContent = text;
    ui.say.hidden = false;

    // 性格角标（07 §3 v1.6）：用户自己打的字，钉在气泡右上角（CSS `::after` + `attr()`，
    // **不新增节点、不占卡片高度**）。空串 = 用户没填 → 角标不出现。
    if (traitText) {
        ui.say.dataset.trait = traitText;
        ui.say.title = traitText;      // 角标只放得下一小截，悬停看全文
    } else {
        clearTrait();
    }
}

/** 摘掉角标。删 `data-trait` 而不是把它设成空串 —— 空串也会命中 `[data-trait]` 选择器。 */
function clearTrait() {
    if (!ui?.say) return;
    delete ui.say.dataset.trait;
    ui.say.removeAttribute("title");
}

/** `display_name` / `preset_key` / `photo_url` 一次拿全（03 §2），逐个字段容错。 */
function applyProfile(data) {
    if (!data || typeof data !== "object") return;

    if (PRESETS[data.preset_key] && data.preset_key !== presetKey) {
        presetKey = data.preset_key;
        if (ui) {
            ui.figure.dataset.preset = presetKey;
            ui.figure.dataset.initial = PRESETS[presetKey].name.slice(0, 1);
            void syncArt(current);
        }
    }

    const displayName = typeof data.display_name === "string" ? data.display_name.trim() : "";
    // 留空 = 用立绘自带的名字（用户可以在设置页把自定义名清掉）
    if (ui) ui.name.textContent = displayName || PRESETS[presetKey].name;

    // 性格（v1.6）：**用户自己打的字**，不是 `personality_key`（那个由预设反查、恒三个值）。
    // 它只在"照片当形象"时才显示成气泡右上角的小角标 —— 预设立绘的性格是画在脸上的。
    traitText = typeof data.personality_text === "string" ? data.personality_text.trim() : "";

    applyPhoto(data.photo_url);
    // 只改了性格（照片没变）时 `applyPhoto()` 会早退（同一个 src 不重设），
    // 所以这里必须自己刷一次角标 —— 否则"保存了性格但卡片没变化"。
    renderSay();
}

async function loadProfile() {
    try {
        applyProfile(await get(PROFILE_URL));
    } catch (error) {
        // 端点还没上线（404）或网络抖了一下：**保持现状**，不把已经显示的照片抹掉。
        console.debug("[pet] 读不到 /pet/profile，照片位按「没有照片」显示：", error.message);
    }
}

/* ---------- 4. 心情：另一条线，别和状态混（07 §5.4） ---------- */

async function loadMood() {
    if (!ui) return;
    try {
        const mood = await get("/pet/state");
        const label = typeof mood?.label === "string" ? mood.label.trim() : "";
        if (!label) throw new Error("mood label 为空");
        ui.mood.textContent = label;    // 原样显示，不改写、不加工
        ui.mood.hidden = false;
    } catch (error) {
        // 拿不到就整行隐藏：不占位、不显示英文 key、不拿 mood 冒充状态
        ui.mood.textContent = "";
        ui.mood.hidden = true;
    }
}

/* ---------- 5. 主循环：5 秒一次（06 §4），后台不跑 ---------- */

async function refresh({ force = false } = {}) {
    if (!ui) return;
    if (inFlight) {
        // 上一轮还没回来：记一个"再跑一次"，别把强制刷新丢掉
        //（pet:done 正好撞上轮询时就是这种情况）
        if (force) queuedForce = true;
        return;
    }
    inFlight = true;
    try {
        await loadAppearance();
        const ok = await loadFacts(force);
        stale = !ok;
        ui.state.classList.toggle("is-stale", stale);
        if (!ok) return;    // 保持当前图 + 灰标签，不回退成 idle
        planSwitch(computeState());
        // 状态没变也要刷新气泡：专注那句「还剩 N 分钟」每分钟都要变（07 §3 v1.5）
        renderSay();
    } finally {
        inFlight = false;
        if (queuedForce) {
            queuedForce = false;
            void refresh({ force: true });
        }
    }
}

function bindPause() {
    const sync = () => ui?.figure.classList.toggle("is-paused", document.hidden || !visible);
    document.addEventListener("visibilitychange", () => {
        sync();
        // 回到前台立即重拉一次（仍受最短停留约束，06 §4）
        if (!document.hidden) void refresh({ force: true });
    });
    if ("IntersectionObserver" in window) {
        const observer = new IntersectionObserver((entries) => {
            visible = entries[0] ? entries[0].isIntersecting : true;
            sync();
        });
        observer.observe(ui.card);
    }
}

/* ---------- 6. 接线入口：app.js 的 boot() 调一次 ---------- */

export function initPet() {
    if (ui) return;
    const card = document.querySelector(".pet-card");
    const figure = card?.querySelector(".pet-figure");
    const art = figure?.querySelector(".pet-art");
    const meta = card?.querySelector(".pet-meta");
    const photo = card?.querySelector(".pet-photo");
    const name = card?.querySelector(".pet-name");
    const state = card?.querySelector(".pet-state");
    const mood = card?.querySelector(".pet-mood");
    const say = card?.querySelector(".pet-say");
    if (!card || !figure || !art || !name || !state || !mood) return;

    ui = { card, figure, art, meta, photo, name, state, mood, say };

    // `data-preset` **只挂在 .pet-figure 上**（一处真值）；值用 preset_key，
    // 不是 personality_key、不是中文名（07 §3 第 3 条）。默认 nuomi。
    presetKey = PRESETS[figure.dataset.preset] ? figure.dataset.preset : "nuomi";
    figure.dataset.preset = presetKey;
    figure.dataset.initial = PRESETS[presetKey].name.slice(0, 1);   // 灰底占位字
    name.textContent = PRESETS[presetKey].name;

    render();
    // 首屏已经画出来了：让"最短停留"对这一次不算数，
    // 否则进页面要先看 3 秒 idle 才切到真实状态（一次可见的闪烁）。
    shownAt = performance.now() - MIN_HOLD_MS;
    bindPause();

    // 照片挂了（文件被删 / 换了机器只拷了 DB）：退回立绘 —— 浏览器破图图标一律不许出现
    //（07 §7 第 3 级同样适用于照片位；`.pet-art` 的 error 只可能是照片，立绘都先 probe 过）。
    art.addEventListener("error", () => {
        if (!photoAsArt) return;
        photoUrl = "";
        setPhotoAsArt(false);
    });

    document.addEventListener("pet:done", () => {
        // 刚完成是**事件**：立即给反馈，但仍受"切换间隔 ≥3 秒"约束（06 §2.1）
        doneAt = performance.now();
        // 缓存里可能还是 running（60 秒缓存），必须让下一轮重拉
        facts.at = Number.NEGATIVE_INFINITY;
        planSwitch("done", { immediate: true });
        void refresh({ force: true });
    });

    // 「开始 / 取消番茄」成功后的事实失效信号（06 §2.1.1）：
    // 只作废两个事实端点的缓存再重拉，**不带任何状态语义** —— 与 pet:done 的分工就在这里。
    document.addEventListener("pet:facts-changed", () => {
        facts.at = Number.NEGATIVE_INFINITY;
        void refresh({ force: true });
    });

    document.addEventListener("pet:profile-changed", () => {
        // 设置页存完照片 / 名字 / 选角后**只发这一个事件**（07 §14.1）：
        // 卡片重读一次 /pet/profile —— 照片、名字、选角一处生效，不做第二套本地状态。
        // ⚠️ 名字与选角共用一个事件：分成两个的话，「改名字」那条会被
        //    `detail.preset === presetKey` 的早退吞掉，卡片上的名字就不跟着变了。
        void loadProfile();
    });

    void loadProfile();
    void loadMood();
    void preloadArt();
    void refresh({ force: true });
    setInterval(() => { if (!document.hidden) void refresh(); }, POLL_MS);
    setInterval(() => { if (!document.hidden) void loadMood(); }, MOOD_REFRESH_MS);
}

/* ---------- 7. 上传 / 删除：给设置页用的两个函数（07 §12 差异 1 / 08 §4） ----------
 *
 * ⚠️ **必须用裸 `fetch` + `FormData`，不能用 `api()`** —— `js/api.js` 会给每个请求
 *    写上 `Content-Type: application/json`，那会把 multipart 的 boundary 一起写死，
 *    浏览器再也补不上 boundary，后端一读就是 400（07 §12 差异 1 第 2 条）。
 *    同理：**绝不手动设 Content-Type**，让浏览器自己写那一行。
 *
 * ⚠️ 字段名固定 `file`（A 的 `UploadFile = File(...)` 参数名），换名字后端收不到。
 *
 * ⚠️ 照片**不发给任何模型**：这里只做"缩放 + 上传"，不读内容、不转 base64（08 §4 第 3 条）。
 */

async function readError(response) {
    try {
        const data = await response.json();
        if (typeof data?.detail === "string" && data.detail) return data.detail;
    } catch {
        // 不是 JSON（502 的 HTML、空体 204…）就走下面的状态码文案
    }
    return `请求失败（${response.status}）`;
}

/** 长边缩到 ≤1024 并压到 ≤300KB，返回可直接 append 的 JPEG Blob（08 §4 第 1 条）。 */
async function shrinkPhoto(file) {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, PHOTO_MAX_EDGE / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("这个浏览器画不出 canvas，换一个试试");
    context.drawImage(bitmap, 0, 0, width, height);
    bitmap.close?.();

    // 质量阶梯 0.9 → 0.8 → 0.7：只降不升；最后一档仍超标也照样发，
    // 交给后端的 5MB 闸门（前端 300KB 只是"发得动"，不是安全边界 ——
    // 后端 `pet_service.MAX_PHOTO_BYTES` = 5MB，长边硬闸 2048px）。
    for (const quality of [0.9, 0.8, 0.7]) {
        const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
        if (blob && (blob.size <= PHOTO_MAX_BYTES || quality === 0.7)) return blob;
    }
    throw new Error("这张图压不动，换一张试试");
}

/** 上传：只认后端的 `{ photo_url }`（A 2026-12-08 明确**不返回** `photo_ref`），本页立刻亮起来。 */
export async function uploadPetPhoto(file) {
    const blob = await shrinkPhoto(file);
    const form = new FormData();
    form.append("file", blob, "pet-photo.jpg");   // 字段名 `file` 写死（A 的 UploadFile 参数名）

    // 裸 fetch：**不设 headers**，浏览器自动带 multipart boundary（07 §12 差异 1）
    const response = await fetch(`/api/v1${PHOTO_URL}`, { method: "POST", body: form });
    if (!response.ok) throw new Error(await readError(response));

    const data = await response.json();
    applyPhoto(data?.photo_url);
    return data;
}

/** 删除：**幂等** —— 没有照片也当成功（A 的 DELETE 也返回 204）。 */
export async function deletePetPhoto() {
    const response = await fetch(`/api/v1${PHOTO_URL}`, { method: "DELETE" });
    // 404 也当"本来就没有"：幂等的要求写在 11 §5，别在这里改成抛错
    if (!response.ok && response.status !== 404) throw new Error(await readError(response));
    applyPhoto(null);
}

/* ---------- 8. 给设置页的两个小出口：名字表与 192 档缩略图 URL ----------
 *
 * ⚠️ 为什么从这里出：选角键 / 中文名 / 资源路径**只允许一处真值**（07 §4.2）。
 *   设置页自己再抄一份 `{nuomi:"糯米"}`，改名字时就会漏掉一边 —— 静默不一致。
 */

/** 三选一的键与中文名（顺序即 PRESETS 的声明顺序）。 */
export function presetOptions() {
    return Object.entries(PRESETS).map(([key, preset]) => ({ key, name: preset.name }));
}

/** 设置页缩略图用 **192 档**（07 §4.1）：384 档只给卡片，别混用。 */
export function presetThumbUrl(key) {
    const art = ART[key];
    return art ? `/assets/pets/${key}/${art.idle}_192.webp` : "";
}


