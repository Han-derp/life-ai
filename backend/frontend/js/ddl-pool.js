// 以 Today 的 DDL 缓存为数据源；直接使用 DDL 原生 priority，不另建字段。
import { patch, post } from "./api.js";
import { localDisplay, showToast } from "./utils.js";

const el = (id) => document.getElementById(id);

const BUCKET_KEY = "life-ai-pool-visual-bucket";

const PRIORITY_LEVELS = [0, 1, 2, 3, 4, 5];
const HIGH_PRIORITY_MIN = 3;

function priorityOptionLabel(priority) {
    if (priority === 0) return "0 · 最低";
    if (priority === 5) return "5 · 最高";
    return String(priority);
}

const QUADRANTS = {
    q1: { label: "高优先级 · 紧急", color: "#e2687a" },
    q2: { label: "高优先级 · 不紧急", color: "#6c5ce7" },
    q3: { label: "低优先级 · 紧急", color: "#e0a33c" },
    q4: { label: "低优先级 · 不紧急", color: "#8b98a6" },
};
const QUADRANT_ORDER = { q1: 0, q2: 1, q3: 2, q4: 3 };

// 每一格在水面里的可用范围（0–1）。留出边缘和四角标题的位置，
// 鱼不会被挤到实线上，也不会压住四角的象限标题。
const QUADRANT_BOX = {
    q1: { x0: 0.045, x1: 0.455, y0: 0.19, y1: 0.44 },
    q2: { x0: 0.545, x1: 0.955, y0: 0.19, y1: 0.44 },
    q3: { x0: 0.045, x1: 0.455, y0: 0.565, y1: 0.88 },
    q4: { x0: 0.545, x1: 0.955, y0: 0.565, y1: 0.88 },
};

// 纵轴：优先级 5 在最上、0 在最下；3–5 属于高优先级，0–2 属于低优先级。
const PRIORITY_Y = { 5: 0.19, 4: 0.315, 3: 0.44, 2: 0.565, 1: 0.7225, 0: 0.88 };

const FISH_SVG = `
<svg viewBox="0 0 66 36" role="presentation" focusable="false">
    <path class="fish-tail" d="M5 18 C11 8 14 7 21 18 C14 29 11 28 5 18 Z"></path>
    <ellipse class="fish-body" cx="38" cy="18" rx="23" ry="11.6"></ellipse>
    <ellipse class="fish-belly" cx="39" cy="21.6" rx="17" ry="5.5"></ellipse>
    <path class="fish-fin" d="M33 7.6 C37 1.6 44 3.6 43 9.2 Z"></path>
    <path class="fish-gill" d="M43 10.5 C46 14 46 22 43 25.5"></path>
    <circle class="fish-eye" cx="51.5" cy="15" r="2.2"></circle>
</svg>`;

let hooks = {
    refreshToday: async () => {},
    openDeadlineList: async () => {},
    editDeadline: () => {},
    acceptDeadline: () => {},
};

let poolItems = [];
let selectedId = null;
let resizeFrame = null;

// 鱼桶：今天完成的鱼（localStorage 按本地日期存，刷新后还在）。
let bucketItems = [];
let bucketDate = "";
let bucketArrivingId = null;
let bucketPending = new Set();
let bucketLoaded = false;
// 上一次渲染时每条 DDL 的状态 / 完整数据；用来识别"刚刚完成"。
let lastItems = new Map();
let statusInitialized = false;
let pressFeedbackInstalled = false;

const mainFish = new Map();
const miniFish = new Map();
const writing = new Set();
let deadlineSnapshot = [];

// ---------- 小工具 ----------

function safeGet(key) {
    try {
        return localStorage.getItem(key);
    } catch (error) {
        return null;
    }
}

function safeSet(key, value) {
    try {
        localStorage.setItem(key, value);
    } catch (error) {
        /* 隐私模式：记不住就记不住 */
    }
}

function todayKey() {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, "0");
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function findItem(id) {
    return poolItems.find((item) => item.id === id) || null;
}

function quadrantOf(priority, urgency) {
    const highPriority = priority >= HIGH_PRIORITY_MIN;
    const urgent = urgency === "urgent" || urgency === "overdue";
    if (highPriority && urgent) return "q1";
    if (highPriority) return "q2";
    if (urgent) return "q3";
    return "q4";
}

function urgencyText(item) {
    if (item.urgency === "overdue") {
        const hours = Math.abs(item.hours_left || 0);
        const days = Math.floor(hours / 24);
        return days >= 1 ? `已逾期 ${days} 天` : "已逾期";
    }
    if (item.hours_left === null || item.hours_left === undefined) return "无截止时间";
    const hours = Math.max(0, item.hours_left);
    if (hours <= 1) return `还剩 ${Math.round(hours * 60)} 分钟`;
    if (hours <= 48) return `还剩 ${Math.round(hours)} 小时`;
    return `还剩 ${Math.round(hours / 24)} 天`;
}

function make(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}

function badge(text, type = "") {
    return make("span", `badge ${type}`.trim(), text);
}

// ---------- 初始化 ----------

function installPressFeedback() {
    if (pressFeedbackInstalled) return;
    pressFeedbackInstalled = true;
    document.addEventListener(
        "pointerdown",
        (event) => {
            const button = event.target.closest("button");
            if (!button || button.disabled) return;
            if (!button.closest(".pool-panel") && !button.closest("#pool-checkin-dialog")) return;
            button.classList.add("is-pressed");
            try {
                // iOS 那种很轻的"哒"；不支持振动的设备就只保留视觉反馈。
                navigator.vibrate?.(6);
            } catch (error) {
                /* 忽略：部分浏览器会禁用振动 */
            }
            clearTimeout(button._pressTimer);
            button._pressTimer = setTimeout(() => button.classList.remove("is-pressed"), 260);
        },
        { passive: true },
    );
    const clearPressed = () => {
        document
            .querySelectorAll(".pool-panel button.is-pressed, #pool-checkin-dialog button.is-pressed")
            .forEach((button) => button.classList.remove("is-pressed"));
    };
    document.addEventListener("pointerup", clearPressed, true);
    document.addEventListener("pointercancel", clearPressed, true);
    document.addEventListener("blur", clearPressed);
}

export function initDdlPool(config = {}) {
    hooks = { ...hooks, ...config };

    const open = el("pool-checkin-open");
    if (open) open.addEventListener("click", () => openCheckin());

    const done = el("pool-checkin-done");
    if (done) done.addEventListener("click", () => el("pool-checkin-dialog")?.close());
    bindResize();
    installPressFeedback();
    renderBucket();
    setInterval(() => renderPool(deadlineSnapshot), 60_000);
}

// 今天页一开始可能是隐藏的（宽度 0），直接量位置会全部叠在中间。
// 用 ResizeObserver 等它真的有了尺寸再摆一次，切回"今天"标签也能自动纠正。
function bindResize() {
    const water = el("pool-water");
    if (water && "ResizeObserver" in window) {
        const observer = new ResizeObserver(() => scheduleRepaint());
        observer.observe(water);
    }
    window.addEventListener("resize", () => scheduleRepaint());
}

function scheduleRepaint() {
    if (resizeFrame) return;
    resizeFrame = requestAnimationFrame(() => {
        resizeFrame = null;
        if (el("pool-water")?.clientWidth) {
            renderFish(el("pool-fish-layer"), poolItems, mainFish, { mini: false });
        }
        if (el("pool-checkin-dialog")?.open) renderMiniFish();
    });
}

// ---------- 主渲染 ----------

export function projectDeadline(item, now = Date.now()) {
    const timestamp = Date.parse(item.due_at || item.due_at_local || "");
    const hours_left = Number.isFinite(timestamp) ? (timestamp - now) / 3_600_000 : null;
    const urgency = hours_left === null ? "scheduled"
        : hours_left < 0 ? "overdue" : hours_left <= 48 ? "urgent" : "scheduled";
    return { ...item, hours_left, urgency, quadrant: quadrantOf(item.priority, urgency) };
}

export function renderPool(deadlineItems) {
    deadlineSnapshot = deadlineItems || [];
    const now = Date.now();
    deadlineItems = deadlineSnapshot.map(item => projectDeadline(item, now));
    ensureBucketDate();
    // 先对比上一次的状态，抓"刚刚完成"的鱼和它此刻的位置。
    // 必须赶在 renderFish 把鱼从 DOM 里删掉之前量。
    const completedTransitions = takeCompletedTransitions(deadlineItems);
    const arrivals = [];
    for (const transition of completedTransitions) {
        if (recordBucketItem(transition.item, transition.before)) arrivals.push(transition);
    }

    const pending = (deadlineItems || []).filter(
        (item) => item.completion_status === "pending" && !item.parent_id,
    );
    // 稳定顺序：同样的数据每次摆出来的位置一样，不会因为数组顺序抖。
    poolItems = [...pending].sort((a, b) => a.id - b.id);

    if (selectedId && !findItem(selectedId)) {
        selectedId = null;
        hideDetail();
    }

    const empty = el("pool-empty");
    if (empty) empty.hidden = poolItems.length > 0;

    renderFish(el("pool-fish-layer"), poolItems, mainFish, { mini: false });
    renderFoot();
    updateDetail();
    renderBucket();

    // 鱼从原位置游一圈，再抛物线跳进鱼桶。多条同时完成就错开一点。
    arrivals.forEach(({ item, before, rect }, index) => {
        // 完成后的 item 象限是 "done"；飞行颜色要用完成前的象限。
        const visual = {
            ...item,
            quadrant: before?.quadrant || item.quadrant,
            priority: before?.priority ?? item.priority,
        };
        void flyFishToBucket(rect, visual, index * 140);
    });

    if (el("pool-checkin-dialog")?.open) {
        renderMiniFish();
        refreshCheckinRows();
    }
}

function renderFoot() {
    const foot = el("pool-foot");
    if (!foot) return;
    foot.textContent = poolItems.length
        ? "每条小鱼代表一项未完成的 DDL。点选小鱼即可查看详情或调整优先级。"
        : "这里暂时没有待办 DDL，新增一项后，小鱼就会出现。";
}

// ---------- 鱼桶 ----------

const BUCKET_SPOTS = [
    [24, 60], [48, 54], [72, 62], [36, 72], [62, 73], [80, 55], [18, 73], [54, 67],
];

function prefersReducedMotion() {
    return Boolean(
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    );
}

function loadBucket() {
    bucketLoaded = true;
    bucketDate = todayKey();
    bucketItems = [];
    try {
        const raw = JSON.parse(safeGet(BUCKET_KEY) || "null");
        if (raw && raw.date === bucketDate && Array.isArray(raw.items)) {
            bucketItems = raw.items
                .filter((item) => item && Number.isFinite(Number(item.id)))
                .slice(-24)
                .map(({id, quadrant}) => ({id, quadrant}));
        }
    } catch (error) {
        bucketItems = [];
    }
}

function saveBucket() {
    safeSet(
        BUCKET_KEY,
        JSON.stringify({ date: bucketDate || todayKey(), items: bucketItems.slice(-24) }),
    );
}

function ensureBucketDate() {
    if (!bucketLoaded) {
        loadBucket();
        return;
    }
    if (bucketDate !== todayKey()) {
        bucketDate = todayKey();
        bucketItems = [];
        saveBucket();
    }
}

function recordBucketItem(item, before) {
    const id = Number(item.id);
    if (!id || bucketItems.some((entry) => Number(entry.id) === id)) return false;
    const quadrant = QUADRANTS[before?.quadrant]
        ? before.quadrant
        : QUADRANTS[item.quadrant]
            ? item.quadrant
            : "q4";
    bucketItems.push({ id, quadrant });
    if (bucketItems.length > 24) bucketItems = bucketItems.slice(-24);
    saveBucket();
    // 先占一个位置，但别立刻显示 —— 等鱼真的跳进桶里再露头，避免"穿帮"。
    bucketPending.add(id);
    setTimeout(() => {
        if (bucketPending.has(id)) splashBucket(id);
    }, 3000);
    return true;
}

function renderBucket() {
    ensureBucketDate();
    const bucket = el("pool-bucket");
    if (!bucket) return;
    const layer = el("pool-bucket-fish");
    const count = el("pool-bucket-count");
    const hint = el("pool-bucket-hint");
    const total = bucketItems.length;
    bucket.classList.toggle("empty", total === 0);
    bucket.setAttribute("aria-label", `鱼桶，本设备今天记录 ${total} 条完成动画`);
    if (count) count.textContent = String(total);
    if (hint) {
        hint.textContent = total
            ? `仅记录本设备观察到的完成${total > 8 ? "，桶里只显示最近 8 条" : ""}。`
            : "鱼桶还空着；完成一条 DDL，鱼就会游一圈再跳进来。";
    }
    if (!layer) return;
    layer.replaceChildren();
    const shown = bucketItems.slice(-8);
    shown.forEach((item, index) => {
        const [left, top] = BUCKET_SPOTS[index % BUCKET_SPOTS.length];
        const fish = document.createElement("span");
        fish.className = "bucket-fish";
        fish.style.left = `${left}%`;
        fish.style.top = `${top}%`;
        fish.style.setProperty("--fish", QUADRANTS[item.quadrant]?.color || "#8b98a6");
        fish.innerHTML = FISH_SVG;
        fish.setAttribute("aria-hidden", "true");
        if (bucketPending.has(Number(item.id))) {
            fish.classList.add("pending");
        } else if (Number(item.id) === bucketArrivingId) {
            fish.classList.add("arriving");
        }
        layer.appendChild(fish);
    });
}

function splashBucket(id) {
    const numericId = Number(id);
    bucketPending.delete(numericId);
    bucketArrivingId = numericId;
    renderBucket();
    const bucket = el("pool-bucket");
    if (bucket) {
        bucket.classList.remove("splashing");
        void bucket.offsetWidth;
        bucket.classList.add("splashing");
        clearTimeout(bucket._splashTimer);
        bucket._splashTimer = setTimeout(() => bucket.classList.remove("splashing"), 780);
    }
    clearTimeout(splashBucket._arriveTimer);
    splashBucket._arriveTimer = setTimeout(() => {
        bucketArrivingId = null;
        renderBucket();
    }, 900);
}

async function flyFishToBucket(rect, item, delay = 0) {
    const bucket = el("pool-bucket-glass") || el("pool-bucket");
    if (!rect || !rect.width || !bucket || prefersReducedMotion()) {
        splashBucket(item.id);
        return;
    }
    const target = bucket.getBoundingClientRect();
    const dx = target.left + target.width / 2 - (rect.left + rect.width / 2);
    const dy = target.top + target.height * 0.56 - (rect.top + rect.height / 2);
    const clone = document.createElement("div");
    clone.className = "pool-fly-fish";
    clone.innerHTML = FISH_SVG;
    clone.style.left = `${rect.left}px`;
    clone.style.top = `${rect.top}px`;
    clone.style.width = `${rect.width}px`;
    clone.style.height = `${rect.height}px`;
    clone.style.setProperty("--fish", QUADRANTS[item.quadrant]?.color || "#8b98a6");
    document.body.appendChild(clone);
    try {
        // 先在原地绕一圈：像鱼摆尾掉头，不是突然被吸走。
        await clone.animate(
            [
                { transform: "translate(0, 0) rotate(0deg)" },
                { transform: "translate(20px, -7px) rotate(-8deg)", offset: 0.26 },
                { transform: "translate(0, -22px) rotate(0deg)", offset: 0.5 },
                { transform: "translate(-20px, -7px) rotate(8deg)", offset: 0.76 },
                { transform: "translate(0, 0) rotate(0deg)" },
            ],
            {
                duration: 760,
                delay,
                easing: "cubic-bezier(.45, .05, .55, .95)",
                fill: "both",
            },
        ).finished;
        // 再画一条抛物线跳进桶里，同时缩小、变淡。
        await clone.animate(
            [
                { transform: "translate(0, 0) scale(1) rotate(0deg)", opacity: 1 },
                {
                    transform: `translate(${dx * 0.45}px, ${dy * 0.45 - 34}px) scale(.72) rotate(-10deg)`,
                    offset: 0.46,
                    opacity: 1,
                },
                {
                    transform: `translate(${dx}px, ${dy}px) scale(.2) rotate(12deg)`,
                    opacity: 0.08,
                },
            ],
            {
                duration: 640,
                easing: "cubic-bezier(.3, .7, .3, 1)",
                fill: "forwards",
            },
        ).finished;
    } catch (error) {
        /* 动画被取消（切页 / 减少动效）也把鱼放进桶 */
    }
    clone.remove();
    splashBucket(item.id);
}

function takeCompletedTransitions(deadlineItems) {
    const transitions = [];
    if (!statusInitialized) {
        lastItems = new Map((deadlineItems || []).map((item) => [item.id, item]));
        statusInitialized = true;
        return transitions;
    }
    const nextItems = new Map();
    for (const item of deadlineItems || []) {
        const before = lastItems.get(item.id);
        nextItems.set(item.id, item);
        if (
            before
            && before.parent_id == null
            && before.completion_status === "pending"
            && item.completion_status === "completed"
        ) {
            const node = mainFish.get(item.id);
            const art = node ? node.querySelector(".pool-fish-art") : null;
            transitions.push({
                item,
                before,
                rect: art ? art.getBoundingClientRect() : null,
            });
        }
    }
    lastItems = nextItems;
    return transitions;
}

// ---------- 鱼 ----------

function createFishNode(item, mini) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pool-fish entering";
    button.dataset.id = String(item.id);

    const art = make("span", "pool-fish-art");
    art.innerHTML = FISH_SVG;
    button.appendChild(art);

    if (mini) {
        // 弹窗里的小池子只是"预览"：不抢焦点、不拦鼠标滚轮。
        button.tabIndex = -1;
        button.setAttribute("aria-hidden", "true");
        button.style.pointerEvents = "none";
    } else {
        const label = make("span", "fish-label");
        button.appendChild(label);
        button.addEventListener("click", () => selectFish(item.id));
    }
    return button;
}

function updateFishNode(node, item, x, y, mini) {
    const previousX = node._poolX;
    const previousQuadrant = node.dataset.quadrant;
    const previousPriority = node.dataset.priority;

    node.style.left = `${x}%`;
    node.style.top = `${y}%`;
    node.style.setProperty("--fish", QUADRANTS[item.quadrant]?.color || "#6c5ce7");
    node.style.setProperty("--fish-size", `${mini ? 26 : 22 + item.priority * 2}px`);

    // 默认鱼头朝左（紧急那侧）；往右游时才把身子转过去。
    if (previousX !== undefined && Math.abs(x - previousX) > 1) {
        node.classList.toggle("swim-right", x > previousX);
    }
    node._poolX = x;

    // 换格或改档 → 一圈水纹，让人看见"它刚刚动了"。
    if (
        (previousQuadrant && previousQuadrant !== item.quadrant)
        || (previousPriority && previousPriority !== String(item.priority))
    ) {
        node.classList.add("just-moved");
        clearTimeout(node._rippleTimer);
        node._rippleTimer = setTimeout(() => node.classList.remove("just-moved"), 1500);
    }
    node.dataset.quadrant = item.quadrant;
    node.dataset.priority = String(item.priority);

    node.classList.toggle("overdue", item.urgency === "overdue");
    node.classList.toggle("selected", !mini && item.id === selectedId);

    if (!mini) {
        const label = node.querySelector(".fish-label");
        if (label && label.textContent !== item.title) label.textContent = item.title;
        const quadrant = QUADRANTS[item.quadrant]?.label || "";
        const title = `${item.title} · ${quadrant} · 截止 ${localDisplay(item.due_at_local)} · ${urgencyText(item)}`;
        if (node.title !== title) node.title = title;
        node.setAttribute(
            "aria-label",
            `${item.title}，${quadrant}，优先级 ${item.priority}/5，${urgencyText(item)}`,
        );
    }
}

function renderFish(layer, list, store, { mini }) {
    if (!layer) return;
    const width = layer.clientWidth;
    const height = layer.clientHeight;
    if (!width || !height) return;

    const positions = layout(list, width, height, mini);
    const wanted = new Set(list.map((item) => item.id));

    for (const [id, node] of store) {
        if (!wanted.has(id)) {
            node.remove();
            store.delete(id);
        }
    }

    for (const { item, x, y } of positions) {
        let node = store.get(item.id);
        let fresh = false;
        if (!node) {
            node = createFishNode(item, mini);
            store.set(item.id, node);
            layer.appendChild(node);
            fresh = true;
        }
        updateFishNode(node, item, x, y, mini);

        if (fresh) {
            // 让浏览器先按"无过渡"落位，再打开过渡 —— 否则新鱼会从池子正中飞出来。
            requestAnimationFrame(() => {
                requestAnimationFrame(() => node.classList.remove("entering"));
            });
        }
    }
}

// 位置 = 象限 + 一个轻量的"别叠在一起"松弛。
// 输入一样 → 结果一样；不用随机数，刷新不会乱跳。
// Exact axis placement: priority controls Y, deadline urgency controls X.
// No collision-relaxation step is allowed to move a task away from its data position.
// Overlapping labels are handled separately by hover/detail UI, not by changing coordinates.
export function layout(list, width, height, mini) {
    return list.map((item) => {
        const box = QUADRANT_BOX[item.quadrant] || QUADRANT_BOX.q4;
        const fx = urgencyFraction(item);
        const priority = Number.isInteger(Number(item.priority))
            ? Math.min(5, Math.max(0, Number(item.priority)))
            : 0;
        const fy = PRIORITY_Y[priority];
        const x = box.x0 + fx * (box.x1 - box.x0);
        const y = Math.min(box.y1, Math.max(box.y0, fy));
        return {
            item,
            x: x * 100,
            y: y * 100,
        };
    });
}

export function urgencyFraction(item) {
    if (item.urgency === "overdue") return 0.04;
    const hours = item.hours_left;
    if (hours === null || hours === undefined) return 0.94;
    if (hours <= 48) return 0.06 + (Math.max(0, hours) / 48) * 0.88;

    // 非紧急区保持严格单调：截止时间越远，位置越靠右；不在 14 天处截平。
    const distance = 1 - (48 / hours);
    return 0.06 + Math.max(0, Math.min(1, distance)) * 0.88;
}

// ---------- 选中一条鱼 ----------

function selectFish(id) {
    if (selectedId === id) {
        selectedId = null;
        hideDetail();
    } else {
        selectedId = id;
        updateDetail();
    }
    for (const [fishId, node] of mainFish) {
        node.classList.toggle("selected", fishId === id && selectedId !== null);
    }
}

function hideDetail() {
    const box = el("pool-detail");
    if (!box) return;
    box.hidden = true;
    box.replaceChildren();
}

function updateDetail() {
    if (!selectedId) return hideDetail();
    const item = findItem(selectedId);
    if (!item) return hideDetail();
    renderDetail(item);
}

function renderDetail(item) {
    const box = el("pool-detail");
    if (!box) return;
    const wasHidden = box.hidden;
    const focusedLevel = box.contains(document.activeElement) ? document.activeElement.dataset.level : null;
    box.hidden = false;
    box.replaceChildren();

    const head = make("div", "pool-detail-head");
    head.append(make("strong", "", item.title), badge(QUADRANTS[item.quadrant]?.label || ""));
    const close = make("button", "mini-button secondary", "收起");
    close.type = "button";
    close.addEventListener("click", () => {
        selectedId = null;
        hideDetail();
        for (const node of mainFish.values()) node.classList.remove("selected");
    });
    head.appendChild(close);

    const meta = make(
        "div",
        "pool-detail-meta",
        `截止 ${localDisplay(item.due_at_local)} · ${urgencyText(item)} · 优先级 ${item.priority}/5`,
    );

    const levels = make("div", "pool-detail-levels");
    levels.appendChild(make("span", "", "优先级（0–5）"));
    for (const priority of PRIORITY_LEVELS) {
        const active = item.priority === priority;
        const button = make("button", `pool-level${active ? " active" : ""}`, String(priority));
        button.type = "button";
        button.dataset.level = String(priority);
        button.title = priorityOptionLabel(priority);
        button.setAttribute("aria-label", `优先级 ${priority}${priority === 0 ? "，最低" : priority === 5 ? "，最高" : ""}`);
        button.setAttribute("aria-disabled", String(writing.has(item.id)));
        button.setAttribute("aria-pressed", String(active));
        button.addEventListener("click", () => changePriority(item.id, priority));
        levels.appendChild(button);
    }

    const actions = make("div", "pool-detail-actions");
    const edit = make("button", "mini-button secondary", "编辑 DDL");
    edit.type = "button";
    edit.addEventListener("click", () => hooks.editDeadline(item));
    const done = make("button", "mini-button", "完成");
    done.type = "button";
    const all = make("button", "mini-button secondary", "全部 DDL");
    all.type = "button";
    all.addEventListener("click", () => void hooks.openDeadlineList().catch(reportError));
    actions.append(edit, done, all);

    done.disabled = writing.has(item.id);
    done.addEventListener("click", () => void writeDeadline(
        item.id, () => post(`/deadlines/${item.id}/complete`, {}),
        `「${item.title}」已完成。`,
    ));
    box.append(head, meta, levels, actions);
    if (focusedLevel) levels.querySelector(`[data-level="${focusedLevel}"]`)?.focus();

    // 第一次展开时才把详情带进视野；后续改档重画不要反复滚页面。
    if (wasHidden) {
        requestAnimationFrame(() => box.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" }));
    }
}

function reportError(error) {
    showToast(error.message, 6000);
}

async function writeDeadline(id, request, success) {
    if (writing.has(id)) return;
    writing.add(id);
    repaint();
    try {
        const updated = await request();
        // 已确认写入才变更界面。先使用同一份缓存，再让 Today 刷新。
        hooks.acceptDeadline(updated);
        showToast(success, 3500);
    } catch (error) {
        reportError(error);
        return;
    } finally {
        writing.delete(id);
        repaint();
    }
    try {
        await hooks.refreshToday();
    } catch (_) {
        // Today 自己提示刷新失败；已保存的项目不回滚成旧值。
    }
}

function changePriority(id, priority) {
    const item = findItem(id);
    if (!item || item.priority === priority || !PRIORITY_LEVELS.includes(priority)) return;
    return writeDeadline(id, () => patch(`/deadlines/${id}`, { priority }), "优先级已保存。");
}

function repaint() {
    renderFish(el("pool-fish-layer"), poolItems, mainFish, { mini: false });
    renderFoot();
    updateDetail();
    if (el("pool-checkin-dialog")?.open) {
        renderMiniFish();
        refreshCheckinRows();
    }
}

function openCheckin() {
    const dialog = el("pool-checkin-dialog");
    if (!dialog) return;
    renderCheckinList();
    if (!dialog.open) dialog.showModal();
    requestAnimationFrame(() => requestAnimationFrame(renderMiniFish));
}

function renderCheckinSummary() {
    const summary = el("pool-checkin-summary");
    if (!summary) return;
    if (!poolItems.length) {
        summary.textContent = "今天池子里没有待办。";
        return;
    }
    summary.textContent = "选择 0–5 档调整优先级，小鱼会自动游到对应位置；越靠上，优先级越高。";
}

function clearMiniFocus() {
    for (const node of miniFish.values()) node.classList.remove("row-focus");
    const water = el("pool-mini-water");
    if (water) water.classList.remove("has-focus");
}

function sortCheckinItems(items) {
    return [...items].sort((a, b) => {
        const order = (QUADRANT_ORDER[a.quadrant] ?? 9) - (QUADRANT_ORDER[b.quadrant] ?? 9);
        if (order !== 0) return order;
        if (a.priority !== b.priority) return b.priority - a.priority;
        const urgency = (a.hours_left ?? Number.MAX_SAFE_INTEGER)
            - (b.hours_left ?? Number.MAX_SAFE_INTEGER);
        if (urgency !== 0) return urgency;
        return a.id - b.id;
    });
}

function renderCheckinList() {
    const container = el("pool-checkin-list");
    if (!container) return;
    renderCheckinSummary();
    clearMiniFocus();
    container.replaceChildren();

    if (!poolItems.length) {
        container.appendChild(
            make("div", "pool-checkin-empty", "今天池子里没有待办 —— 加点 DDL，鱼才会游进来。"),
        );
        return;
    }

    for (const item of sortCheckinItems(poolItems)) {
        container.appendChild(checkinRow(item));
    }
}

function checkinRow(item) {
    const row = make("article", "pool-checkin-row");
    row.dataset.id = String(item.id);
    row.dataset.priority = String(item.priority);

    const main = make("div", "pool-checkin-main");
    const icon = make("span", "pool-checkin-fish");
    icon.innerHTML = FISH_SVG;
    icon.style.setProperty("--fish", QUADRANTS[item.quadrant]?.color || "#6c5ce7");

    const titleBox = make("div", "pool-checkin-title");
    const title = make("strong", "", item.title);
    const meta = make(
        "span",
        "pool-checkin-meta",
        `截止 ${localDisplay(item.due_at_local)} · ${urgencyText(item)} · 优先级 ${item.priority}/5 · ${QUADRANTS[item.quadrant]?.label || ""}`,
    );
    titleBox.append(title, meta);
    main.append(icon, titleBox);

    const levels = make("div", "pool-levels");
    levels.setAttribute("role", "group");
    levels.setAttribute("aria-label", `${item.title} 的优先级（0 至 5）`);
    for (const priority of PRIORITY_LEVELS) {
        const active = item.priority === priority;
        const button = make(
            "button",
            `pool-level${active ? " active" : ""}`,
            String(priority),
        );
        button.type = "button";
        button.dataset.level = String(priority);
        button.title = priorityOptionLabel(priority);
        button.setAttribute("aria-label", `优先级 ${priority}${priority === 0 ? "，最低" : priority === 5 ? "，最高" : ""}`);
        button.setAttribute("aria-disabled", String(writing.has(item.id)));
        button.setAttribute("aria-pressed", String(active));
        button.addEventListener("click", () => changePriority(item.id, priority));
        levels.appendChild(button);
    }

    row.append(main, levels);
    updateCheckinRow(row, item);

    // 鼠标 / 键盘落在这一行，小池子里对应的鱼就亮一下 ——
    // 否则"我改的到底是哪条鱼"要靠颜色猜。
    const focusFish = (on) => {
        const fish = miniFish.get(item.id);
        if (fish) fish.classList.toggle("row-focus", on);
        const water = el("pool-mini-water");
        if (water) water.classList.toggle("has-focus", on);
    };
    row.addEventListener("mouseenter", () => focusFish(true));
    row.addEventListener("mouseleave", () => focusFish(false));
    row.addEventListener("focusin", () => focusFish(true));
    row.addEventListener("focusout", () => focusFish(false));

    return row;
}

function updateCheckinRow(row, item) {
    row.dataset.quadrant = item.quadrant;
    row.dataset.priority = String(item.priority);

    const icon = row.querySelector(".pool-checkin-fish");
    if (icon) icon.style.setProperty("--fish", QUADRANTS[item.quadrant]?.color || "#6c5ce7");

    const meta = row.querySelector(".pool-checkin-meta");
    if (meta) {
        meta.textContent = `截止 ${localDisplay(item.due_at_local)} · ${urgencyText(item)} · 优先级 ${item.priority}/5 · ${QUADRANTS[item.quadrant]?.label || ""}`;
    }

    for (const button of row.querySelectorAll("[data-level]")) {
        const active = Number(button.dataset.level) === item.priority;
        button.classList.toggle("active", active);
        button.setAttribute("aria-disabled", String(writing.has(item.id)));
        button.setAttribute("aria-pressed", String(active));
    }

}

function refreshCheckinRows() {
    const container = el("pool-checkin-list");
    if (!container) return;
    renderCheckinSummary();

    const rows = [...container.querySelectorAll(".pool-checkin-row")];
    const rowById = new Map(rows.map((row) => [Number(row.dataset.id), row]));
    // 数据集合变了（比如弹窗开着时新建 / 删掉了 DDL）→ 整表重画。
    const rowIds = rows.map((row) => Number(row.dataset.id)).sort((a, b) => a - b).join(",");
    const wantedIds = poolItems.map((item) => item.id).sort((a, b) => a - b).join(",");
    if (rowIds !== wantedIds) {
        renderCheckinList();
        return;
    }

    const sorted = sortCheckinItems(poolItems);
    const currentOrder = rows.map((row) => Number(row.dataset.id)).join(",");
    const wantedOrder = sorted.map((item) => item.id).join(",");

    for (const item of sorted) {
        const row = rowById.get(item.id);
        if (row) updateCheckinRow(row, item);
    }

    // 同一批任务的象限 / 截止时间变化时，保留行节点并按新优先级移动。
    // 这样不会重建整张表，也能保留用户正在操作的控件与键盘焦点。
    if (currentOrder !== wantedOrder) {
        const activeElement = document.activeElement;
        const activeRow = activeElement?.closest?.(".pool-checkin-row");
        const focusedId = activeRow && container.contains(activeRow)
            ? Number(activeRow.dataset.id)
            : null;
        const focusedLevel = activeElement?.dataset?.level ?? null;
        const scrollPanel = el("pool-checkin-dialog")?.querySelector(".pool-checkin");
        const scrollTop = scrollPanel?.scrollTop ?? 0;

        for (const item of sorted) {
            const row = rowById.get(item.id);
            if (row) container.appendChild(row);
        }

        if (scrollPanel) scrollPanel.scrollTop = scrollTop;

        // 某些浏览器移动聚焦中的节点时会把焦点退回 body；只在确实丢焦时恢复。
        if (focusedId !== null && activeElement && document.activeElement !== activeElement) {
            const focusedRow = rowById.get(focusedId);
            const target = focusedLevel
                ? focusedRow?.querySelector(`[data-level="${focusedLevel}"]`)
                : focusedRow?.querySelector("button");
            target?.focus({ preventScroll: true });
        }
    }
}

function renderMiniFish() {
    const layer = el("pool-mini-fish-layer");
    if (!layer) return;
    renderFish(layer, poolItems, miniFish, { mini: true });
}
