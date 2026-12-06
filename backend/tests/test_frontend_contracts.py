"""前端契约测试（静态检查，不需要浏览器）。

## 为什么要有这个文件

这一轮用户实测抓到的 **6 个 bug 全是前端** ✗ —— 而且全是**静默**的那一类：
代码在跑、元素在、事件也挂上了，就是不工作：

| bug | 静默的原因 |
|---|---|
| `.chat-view { display: grid }` 盖掉 `hidden` | 关掉的页面还在渲染 |
| `.dialog-layer { display: grid }` 同上 | 关掉的弹层铺满整屏 → 界面变哑 |
| `.chat-image-preview { display: flex }` 同上 | 缩略图永远挂着，× 看着点不动 |
| `el("typo")` | 查不到的元素 → 什么都不会发生 |

**它们不会抛异常，所以只能靠人去截图发现** ✗。
这个文件就盯这一类：**"本该报错却静默"的东西。**

⚠️ 它**不测交互**（不跑浏览器、不点按钮）——
那是另一件事（真的 E2E）。这里只保证"零件都在、护栏都在"。
"""

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def _read(name: str) -> str:
    return (FRONTEND / name).read_text(encoding="utf-8")


def _scripts() -> list[Path]:
    return sorted((FRONTEND / "js").glob("*.js"))


# ---------- 1. 全局 [hidden] 护栏 ----------


def test_the_global_hidden_guard_exists():
    """★★ 这条盯的是**同一个坑踩了三次**的那件事。

    三次全是"基类里的 `display` 盖掉了 `hidden` 自带的 `display: none`" ✗：
    `.chat-view` / `.dialog-layer` / `.chat-image-preview`。

    ⚠️ `!important` 是**必须**的 —— 类选择器的优先级高于 `hidden` 的 UA 样式，
    没有它这条规则就是摆设 ✗。
    """
    css = _read("style.css")

    assert re.search(
        r"\[hidden\]\s*\{[^}]*display:\s*none\s*!important", css
    ), "全局 [hidden] 护栏不见了 —— 那个坑会立刻回来 ✗"


# ---------- 2. 元素 id ----------


def test_every_element_id_the_js_looks_up_exists():
    """★ `el("typo")` 不会报错，只会**静默什么都不做** ✗。

    "去掉这张图点不动"就是这一类：代码在跑、按钮在、事件也挂上了，
    某个 id 对不上，于是点击静默失效 ✓。
    """
    available = set(re.findall(r'id="([^"]+)"', _read("index.html")))
    for path in _scripts():
        # JS 动态创建的元素（`select.id = "..."`）也算存在 ✓
        available |= set(re.findall(r'\.id\s*=\s*"([^"]+)"', path.read_text("utf-8")))

    used: set[str] = set()
    for path in _scripts():
        used |= set(re.findall(r'el\(\s*"([^"]+)"\s*\)', path.read_text("utf-8")))

    missing = sorted(used - available)
    assert not missing, f"这些 id 在 HTML 和 JS 里都找不到：{missing}"


# ---------- 3. 引用的文件 ----------


def test_every_module_the_page_loads_exists():
    """引一个不存在的 js / css，浏览器只会**静默 404** ✗ —— 页面半死不活。"""
    html = _read("index.html")

    for ref in re.findall(r'(?:src|href)="((?:js/|style\.css)[^"]*)"', html):
        assert (FRONTEND / ref).exists(), f"index.html 引了不存在的文件：{ref}"


def test_every_relative_import_resolves():
    """★ `import ... from "./x.js"` 指向一个不存在的文件 → **整个模块都不执行** ✗。

    这次加 `theme.js` 时就是这样：忘了建文件的话，
    `settings.js` 会整个哑掉，而页面上只会少一块，不会报错 ✓。
    """
    for path in _scripts():
        for ref in re.findall(r'from\s+"(\.[^"]+)"', path.read_text("utf-8")):
            assert (path.parent / ref).exists(), f"{path.name} 引了不存在的 {ref}"


# ---------- 4. 「计划」三张卡的三类筛选（两端契约） ----------
#
# 用户 2026-10-05 要求：点开卡片的列表页要"分三类，可以选择看哪一类" ✓。
#
# ⚠️ 这是一处**新的两端契约** ✗：HTML 里的筛选按钮 ↔ `today.js` 里的 `PLAN_FILTERS` ✓。
# 两边不一致时，**两种方向都是静默的** ✓：
#
#   · HTML 加了按钮、JS 没认 → 点了**什么都不发生** ✗
#   · JS 认了 HTML 上不存在的值 → 那一类**永远看不到** ✗
#
# 两种情况都不会报错 ✓ —— 正是这个文件要盯的那一类 ✓。

PLAN_KINDS = {"schedule": "日程", "deadline": "DDL", "habit": "习惯"}


def test_each_plan_list_offers_exactly_the_three_filters():
    html = _read("index.html")
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")

    for kind, label in PLAN_KINDS.items():
        block = re.search(rf'data-list-filter="{kind}"(.*?)</div>', html, re.S)
        assert block, f"{label} 的三类筛选按钮不见了 ✗"
        html_values = re.findall(r'data-filter-value="([^"]+)"', block.group(1))

        declared = re.search(rf'{kind}:\s*\[([^\]]+)\]', today_js)
        assert declared, f"today.js 里找不到 {kind} 的 PLAN_FILTERS ✗"
        js_values = re.findall(r'"([^"]+)"', declared.group(1))

        assert len(html_values) == 3, f"{label} 应该正好三类，现在是 {html_values}"
        assert html_values == js_values, (
            f"{label} 的筛选按钮和 today.js 的 PLAN_FILTERS 对不上："
            f"HTML={html_values} JS={js_values}"
        )


def test_the_plan_summary_cards_and_list_containers_exist():
    """⚠️ 三张摘要卡各要一个"只放一条"的容器 ✓，列表页各要一个列表容器 ✓。

    `el("...")` 的静态检查（上面那条）其实已经覆盖了 ✓ ——
    这里额外锁的是**成对存在** ✓：少了列表容器的话，
    卡片点开是一个**永远空着的**弹窗 ✗，而代码不会报错 ✓。
    """
    html = _read("index.html")
    ids = set(re.findall(r'id="([^"]+)"', html))

    for kind, label in PLAN_KINDS.items():
        assert f"{kind}-summary" in ids, f"{label} 摘要卡的容器不见了 ✗"
        assert f"{kind}-all-list" in ids, f"{label} 列表的容器不见了 ✗"
        assert f"{kind}-list-dialog" in ids, f"{label} 的列表弹窗不见了 ✗"
        assert f"plan-card-{kind}" in ids, f"{label} 的摘要卡不见了 ✗"


# ---------- 5. 确认层必须在 top layer 里 ----------
#
# ⚠️ 这是**用户实测抓到的**一个 bug ✓（2026-10-06）：
#
#   "展开详情页后，如果删除某个日程 / ddl / 习惯，
#    删除界面被压在详情页下面，需要关掉详情页才能点掉删除。"
#
# 病因：`showModal()` 打开的 `<dialog>` 在浏览器的 **top layer** 里 ✓，
# 那一层**凌驾于所有 z-index 之上** ✗ —— 所以确认层只要是个普通 div，
# 无论 `z-index` 写多大都压不过它 ✓（去调 z-index 是白费力气 ✓）。
#
# ⚠️ 这条测试锁的是**机制**（`<dialog>` + `showModal()`）而不是措辞 ✓ ——
# 因为那个机制就是**唯一**能满足"出现在模态弹窗之上"的办法 ✓。
# 有人把它改回 `position: fixed` 的 div，这条就会红 ✓。


def test_the_confirm_layer_is_a_top_layer_dialog():
    utils_js = (FRONTEND / "js" / "utils.js").read_text("utf-8")

    assert 'createElement("dialog")' in utils_js, (
        "确认层不是 <dialog> 了 ✗ —— 普通 div 压不过 showModal() 打开的详情弹窗，"
        "删除确认会被压在底下（2026-10-06 用户实测过）✗"
    )
    assert "showModal()" in utils_js, (
        "确认层没有走 showModal() ✗ —— 不进 top layer 就压不过详情弹窗 ✓"
    )
    # ⚠️ 反面：不能再靠 `hidden` 开关它 ✗（`<dialog>` 的开关是 `open` ✓）。
    assert "dialogLayer.hidden" not in utils_js, (
        "确认层还在用 `hidden` 开关 ✗ —— <dialog> 的开关是 `open` ✓"
    )


def test_the_escape_key_still_settles_the_promise():
    """⚠️ 这是同一个 bug 的另一半 ✓，而且它**从来没被发现过** ✗。

    `showDialog()` 返回一个 promise，调用方 `await` 它 ✓。
    Esc 关掉弹层时如果不结算它，那行代码会**永远挂住** ✓ ——
    不报错、没反应，而且用户下次点同一个按钮还会再挂一个 ✓。
    """
    utils_js = (FRONTEND / "js" / "utils.js").read_text("utf-8")

    assert re.search(r'addEventListener\(\s*"close"', utils_js), (
        "确认层没有监听 close ✗ —— 用 Esc 关掉时那个 promise 永远不结算 ✓"
    )


def test_nobody_uses_the_browser_native_dialogs():
    """⚠️ `window.confirm` / `alert` / `prompt` 一律不许用 ✓。

    `utils.js` 顶上写着为什么 ✓：破坏性操作要**一次摆清所有选项**
    （"只删聊天 / 连记忆一起删 / 连档案也抹掉"），而原生对话框只能问是非 ✓；
    而且它的样式和界面其余部分完全对不上 ✓。

    ⚠️ 这条是**清完最后一处之后**才加的 ✓ —— 习惯的「归档」曾经是全项目
    唯一残留的 `confirm()` ✓（2026-10-06 顺手换掉了 ✓）。

    ⚠️ 前瞻 / 后顾的写法有讲究 ✓：`(?<![\\w])` 而不是 `(?<![\\w.])` ✗ ——
    后者会把 **`window.confirm(...)`** 漏掉 ✓，而那是原生对话框**最常见**的写法 ✓
    （第一版就写漏了 ✓，用一个假样本当场试出来 ✓）。
    `confirmDialog(` 这种则天然不会被抓 ✓（`confirm` 后面不是 `(` ✓）。
    """
    offenders = []
    for path in _scripts():
        for match in re.finditer(r"(?<!\w)(confirm|alert|prompt)\s*\(", path.read_text("utf-8")):
            offenders.append(f"{path.name}: {match.group(1)}()")

    assert not offenders, f"这些地方在用浏览器原生对话框：{offenders}"

# ---------- 6. 宠物卡的两个跨模块事件 ----------
#
# ⚠️ 2026-12-05 真机复测抓到的现象 ✓：点「开始专注」后，宠物卡最长 **60 秒** 才进
# `focus` ✗；点「取消」后最长 60 秒仍显示「在陪你专注」✗。
#
# 病因不在状态机 ✓ —— `pet.js` 的两个事实端点做了 60 秒内存缓存（06 §6），
# 而 `today.js` 的「开始 / 取消」**从不通知它** ✗。
#
# ⚠️ 这类断链**完全静默** ✓：
#   · 事件没人派 → 卡片停在旧结论（不报错）
#   · 派了没人听 → 同样什么都不发生
# 两边各少一行，页面看起来完全正常，只是"点了没反应" ✗ —— 正是本文件要盯的那一类 ✓。

PET_EVENTS = {
    "pet:done": ("结束并记录", 1),
    "pet:facts-changed": ("开始 / 取消各一次", 2),
}


def test_pet_events_are_dispatched_and_listened_on_both_ends():
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")

    for event, (where, expected) in PET_EVENTS.items():
        dispatched = len(re.findall(rf'dispatchEvent\(new CustomEvent\("{event}"\)\)', today_js))
        assert dispatched == expected, (
            f"today.js 里 {event} 应该派发 {expected} 次（{where}），现在是 {dispatched} 次 ✗ —— "
            "少一次就有按钮要干等 60 秒缓存过期才生效"
        )
        assert f'addEventListener("{event}"' in pet_js, (
            f"pet.js 没有监听 {event} ✗ —— 今天页通知了也没人接"
        )


def test_pet_preloads_all_four_states():
    """`05` §8.1：进页面预载 4 态；少一张，切过去就会闪一帧空白 ✓。

    ⚠️ `onload` 不够 —— 必须等 `decode()`（§8.1 第 2 条 / §8.2），
    否则"已下载未解码"的图在赋值 `src` 的那一帧仍是空白 ✗。
    """
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")

    assert "preloadArt" in pet_js, "pet.js 的预载入口不见了 ✗（05 §8.1）"
    assert "image.decode()" in pet_js, (
        "探测只等 onload、不等 decode() ✗ —— 换 src 那一帧可能空白（05 §8.1）"
    )
    assert 'const STATES = ["idle", "focus", "done", "rest"]' in pet_js, (
        "pet.js 的 STATES 四态常量不见了或被改了 ✗ —— data-state 只允许这四个值（07 §3）"
    )

# ---------- 7. 照片上传的两端契约（W4-5 / 08 §4） ----------
#
# ⚠️ 这一组盯的是上传那条路**唯一能踩塌的坑** ✓：
#   `js/api.js` 的 `api()` 给每个请求写死 `Content-Type: application/json`
#   → multipart 的 boundary 当场作废 → 后端收到的是"根本不是 multipart"的 400 ✓。
#
# 两边都**不会报错** ✓：前端只 toast 一句「请求失败（400）」，
# 界面上就是"照片一直不出现" ✗ —— 正是本文件要盯的那一类 ✓。
#
# ⚠️ 字段名 `file` 是 A 的 `UploadFile = File(...)` 参数名 ✓，
#    改成 `photo` 之类后端直接 422 ✓（11 §5 的钉死条款）。

PHOTO_FIELD = "file"
PHOTO_ACCEPT = "image/jpeg,image/png,image/webp"


def test_the_photo_upload_never_goes_through_the_json_helper():
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")

    assert "FormData" in pet_js, "照片上传没走 FormData ✗ —— 手搓 body 一定缺 boundary"
    assert "fetch(`/api/v1${PHOTO_URL}`" in pet_js, (
        "上传 / 删除必须用**裸 fetch** 打 /pet/profile/photo ✗ —— "
        "走 api() 会被写死成 application/json，multipart 直接失效（07 §12 差异 1）"
    )
    for call in ('api("/pet/profile/photo"', 'post("/pet/profile/photo"',
                 'put("/pet/profile/photo"'):
        assert call not in pet_js, (
            f"照片端点走了 JSON 助手：{call} ✗ —— 后端只会收到 400，而界面只显示"
            "「请求失败（400）」，看不出是这里的问题"
        )
    assert not re.search(r'"Content-Type"\s*:', pet_js), (
        "pet.js 手动设了 Content-Type ✗ —— 会把浏览器自动生成的 multipart boundary 冲掉"
    )


def test_the_upload_field_name_and_the_accepted_types_are_pinned():
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")
    settings_js = (FRONTEND / "js" / "settings.js").read_text("utf-8")

    assert f'form.append("{PHOTO_FIELD}"' in pet_js, (
        f'上传字段名不是 "{PHOTO_FIELD}" ✗ —— 后端是 UploadFile = File(...)，'
        "名字对不上就是 422，而且前端只会说「请求失败（422）」"
    )
    assert f'const PHOTO_ACCEPT = "{PHOTO_ACCEPT}"' in settings_js, (
        "accept 的三个格式被改了 ✗ —— gif / svg 故意不在白名单（会动 / 会带脚本，08 §4）"
    )

    # ⚠️ 设置页存完要让**卡片自己重读**：少一处，那一个改动就要等刷新页面才看得见 ✓
    assert 'addEventListener("pet:profile-changed"' in pet_js, (
        "pet.js 没监听 pet:profile-changed ✗ —— 换完照片 / 改完名字，卡片不会自己变"
    )
    dispatched = settings_js.count('dispatchEvent(new CustomEvent("pet:profile-changed"))')
    assert dispatched == 4, (
        f"设置页应该在「改名 / 换照片 / 去掉照片 / 换立绘」四处通知卡片，现在只有 {dispatched} 处 ✗ —— "
        "漏掉的那一处，用户会以为没保存成功"
    )

