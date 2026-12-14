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


def test_each_plan_list_offers_all_status_filters():
    html = _read("index.html")
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")

    for kind, label in PLAN_KINDS.items():
        block = re.search(rf'data-list-filter="{kind}"(.*?)</div>', html, re.S)
        assert block, f"{label} 的三类筛选按钮不见了 ✗"
        html_values = re.findall(r'data-filter-value="([^"]+)"', block.group(1))

        declared = re.search(rf'{kind}:\s*\[([^\]]+)\]', today_js)
        assert declared, f"today.js 里找不到 {kind} 的 PLAN_FILTERS ✗"
        js_values = re.findall(r'"([^"]+)"', declared.group(1))

        expected_count = 4 if kind in {"schedule", "deadline"} else 3
        assert len(html_values) == expected_count, f"{label} 筛选项数量不正确：{html_values}"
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
    assert dispatched == 5, (
        f"设置页应该在「改名 / 换照片 / 去掉照片 / 换立绘 / 填性格」五处通知卡片，"
        f"现在只有 {dispatched} 处 ✗ —— 漏掉的那一处，用户会以为没保存成功"
    )


# ---------- 8. A 的 2026-12-08 六条书面回复：能落进代码的两条 ----------
#
# A 回话：`/pets` 不进 `PUBLIC_PATHS` ／ 无照片 `photo_url` 恒 `null` ／ `photo_ref` 不暴露 ／
# `just_completed` = **10 秒** ／ `resting` 暂不提供 ／ `rest` 保留前端 23:00–06:00 兜底。
#
# 六条里只有两条会落进前端代码，而且**错了都不报错** ✓：
#   · `done` 窗口：本地 8 秒、接口 10 秒 → 8–10 秒那一段两边对不上，卡上会"闪一下" ✗
#   · `photo_ref`：A 不返回它，前端若去读 → 拿到 `undefined`，照片永远按"没照片"渲染 ✗

DONE_WINDOW_MS = 10000          # `03` §4 第 3 条 / `06` §2.1：A 定的 `just_completed` 窗口


def test_the_done_window_is_the_same_ten_seconds_as_the_api():
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")

    assert f"const DONE_WINDOW_MS = {DONE_WINDOW_MS};" in pet_js, (
        "`done` 窗口不是 10 秒 ✗ —— A 2026-12-08 已定 `just_completed` = 10 秒，"
        "两套必须同窗，否则 8–10 秒带里接口说 done、本地已经回 idle"
    )
    assert "performance.now() - doneAt < DONE_WINDOW_MS" in pet_js, (
        "`DONE_WINDOW_MS` 定义了却没进判定 ✗ —— 改常量等于没改（06 §2 第 3 条）"
    )


def test_the_frontend_never_reads_photo_ref():
    """A 明确 `photo_ref` 不暴露（后端存储引用）；前端去访问它就是**静默**永远没照片。

    ⚠️ 只盯 `.photo_ref` 这种**属性访问** —— 注释里提到这个名字是允许的（正是"别读它"的说明）。
    """
    for path in _scripts():
        source = path.read_text("utf-8")
        assert not re.search(r"\.photo_ref\b", source), (
            f"{path.name} 访问了 `photo_ref` ✗ —— A 已明确不返回它（2026-12-08），"
            "`undefined` 会让照片永远按「没照片」渲染，且不会报错"
        )


# ---------- 9. 调了却没定义的辅助函数（2026-12-08 真机截图抓到的） ----------
#
# 用户原话：「可是这个界面中『你家的它』没有能点击的缩略卡」——截图里
# 「外观」和「你家的它」**两块都是空壳**（连一句字都没有），而「访问密码」「模型分档」是好的 ✓。
#
# 病因：`renderTheme()` 里 `modeCard({...})` 的**定义被删掉了** ——
# 一次"清理基线"把它整段丢了，调用点却留着 ✗。
# 于是打开设置页就抛 `ReferenceError: modeCard is not defined` →
# `loadSettings()` 那**一个大** try/catch 接住 → 排在它后面的
# `renderPersona()` / `renderExtraction()` / `renderPet()` **一行都没跑** ✗。
#
# 页面上不会报错，只有控制台有答案 ✓ —— 正是这个文件要盯的"本该报错却静默"。

def test_the_theme_card_helper_is_defined_where_it_is_called():
    """★ `renderTheme()` 调的 `modeCard()` 必须真的定义在同一个模块里。

    ⚠️ 缺了它**不是"外观少一块"那么小**：它是一个 `ReferenceError`，
    会把同一批里的另外三块面板一起变成空白 ✗（见下面的隔离测试）。
    """
    settings_js = (FRONTEND / "js" / "settings.js").read_text("utf-8")

    assert "modeCard({" in settings_js, (
        "renderTheme() 不再用 modeCard() 了 —— 这条护栏可以删，但先确认外观那块还在渲染 ✓"
    )
    assert re.search(r"^function modeCard\(\{", settings_js, re.M), (
        "renderTheme() 调了 modeCard()，模块里却没有它的定义 ✗ —— 打开设置页会抛 "
        "ReferenceError，「外观」和「你家的它」会一起变成空白（2026-12-08 就是这样）"
    )


def test_one_broken_panel_cannot_blank_the_others():
    """★ 一块面板异常，**不许**把后面几块一起拖成空白 ✓。

    静态盯的是结构：这几块必须各自过一层 `renderPanel(...)` 的 try ✓。
    「外观」那块就是上次的受害者 —— 它挂在 `renderPet()` **前面**，
    所以它一抛，宠物卡片的入口就永远不出现了 ✗。
    """
    source = (FRONTEND / "js" / "settings.js").read_text("utf-8")
    body = re.search(r"export async function loadSettings\(\).*?\n}\n", source, re.S)
    assert body, "loadSettings() 不见了 ✗"
    block = body.group(0)

    for title, render in [
        ("外观", "renderTheme"),
        ("TA 是谁", "renderPersona"),
        ("记忆抽取", "renderExtraction"),
        ("你家的它", "renderPet"),
    ]:
        assert f'renderPanel("{title}", {render})' in block, (
            f"`{render}()` 没走 `renderPanel(\"{title}\", ...)` ✗ —— "
            "它一旦抛异常，同一批里排在它后面的面板会一起空白，而且只有控制台知道"
        )


# ---------- 10. 照片当形象 + 状态气泡（2026-12-09 用户要求） ----------
#
# 用户原话：「选用自己宠物的照片的时候旁边仍有默认形象的立绘，我希望他自己的宠物形象
# 可以替换掉默认形象」＋「照片上体现不出四种状态 —— 在照片旁边放一个对话框，
# 里面一行状态说明（待机 / 专注还剩几分钟 / 刚完成 / 夜深）」。
#
# ⚠️ 这一组盯的还是"静默"那一类：
#   · `syncArt()` 不让位 → 5 秒一轮的轮询把照片换回预设立绘（照片闪一下又没了 ✗）
#   · 气泡漏一个状态 → 那一态在照片上与其他三态一模一样，用户只能靠猜 ✗
#   · 分钟数写死 12 → 每一轮番茄都在说同一句假话 ✗

SAY_LINES = {
    "idle": "待机中，我在这儿等你回来呀",
    "done": "刚陪你走完一轮，辛苦了，歇口气吧",
    "rest": "夜深啦，要早点睡哦",
}


def test_the_photo_replaces_the_illustration():
    """★ 有照片 → `.pet-art` 的 src 就是 `photo_url`，不是预设立绘（07 §3 v1.5）。"""
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")
    settings_js = (FRONTEND / "js" / "settings.js").read_text("utf-8")
    html = _read("index.html")
    css = _read("style.css")

    assert re.search(r'figure\.classList\.toggle\("is-photo", enabled\)', pet_js), (
        "照片当形象的分支不见了 ✗ —— 照片会退回 48px 小头像，旁边还是我们给的立绘"
    )
    assert "ui.art.src = photoUrl;" in pet_js, (
        "照片没进 `.pet-art` 的 src ✗ —— 卡片上不会有用户家那只"
    )

    body = re.search(r"async function syncArt\(state\) \{(.*?)\n\}", pet_js, re.S)
    assert body and "if (photoAsArt) return;" in body.group(1), (
        "`syncArt()` 没给照片让位 ✗ —— 5 秒一轮的轮询会把照片换回预设立绘，"
        "用户看到的是「照片闪一下又没了」，而且不报错"
    )

    assert re.search(r"\.pet-figure\.is-photo \.pet-art\s*\{", css), (
        "`.pet-figure.is-photo .pet-art` 的样式没了 ✗ —— 矩形照片会硬贴在 120px 方框里"
    )

    # 48px 小头像**停用但 DOM 保留**（删 DOM 要同步改 §3 与本文件）
    assert re.search(r'class="pet-photo"[^>]*hidden', html, re.S), (
        "`.pet-photo` 不再是 hidden 默认态 ✗ —— 有照片时会出现两张同一只的照片"
    )

    # 照片盖住立绘时，三选一按钮会「点了没反应」—— 设置页必须把这件事说出来
    assert "下面三张是备用立绘" in settings_js, (
        "设置页没告诉用户「有照片时三选一只是备用立绘」✗ —— 点完看不到变化，"
        "会被当成没保存成功"
    )


def test_the_speech_bubble_covers_all_four_states():
    """★ 照片不会换姿势，四态只能靠气泡说清（07 §3 v1.5）。"""
    html = _read("index.html")
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")
    css = _read("style.css")

    assert re.search(r'<p class="pet-say"\s+hidden></p>', html), (
        "`index.html` 里没有默认 hidden 的 `.pet-say` ✗ —— 照片当形象时没有状态说明"
    )

    for state, line in SAY_LINES.items():
        assert f'{state}: "{line}"' in pet_js, (
            f"`{state}` 那句气泡不见了或被改了 ✗ —— 那一态在照片上和其他三态一模一样"
        )
    assert "我陪着你专注，还剩 ${minutes} 分钟，加油" in pet_js, (
        "专注那句的模板不见了 ✗ —— 要么没分钟数，要么写死了「12 分钟」"
    )

    # 分钟数必须是**现算**的：缓存只存后端给的原始数字（红线 3：不存结论）
    assert "plannedMinutes: session?.planned_minutes ?? null" in pet_js, (
        "`planned_minutes` 没进事实缓存 ✗ —— 气泡算不出「还剩 N 分钟」"
    )
    assert "focusSeconds: session?.focus_seconds ?? 0" in pet_js, (
        "`focus_seconds` 没进事实缓存 ✗ —— 暂停 / 恢复之后剩余分钟会算错"
    )
    assert "Math.max(1, Math.ceil(" in pet_js, (
        "超时番茄会显示「还剩 0 分钟」✗ —— 后端不会自动结束它（06 §3 第 2 条）"
    )

    say = re.search(r"function renderSay\(\) \{(.*?)\n\}", pet_js, re.S)
    assert say and "if (!photoAsArt)" in say.group(1), (
        "气泡没按「有没有照片」开关 ✗ —— 用预设立绘的用户会看到多余的一句话，"
        "或者照片用户永远看不到它"
    )

    assert re.search(r"\.pet-say\s*\{", css) and ".pet-say::before" in css, (
        "气泡的样式（含小尖角）不见了 ✗ —— 那行字会变成普通段落，看不出是谁在说话"
    )


# ---------- 11. 宠物性格：用户自己填（2026-12-09 用户要求） ----------
#
# 用户原话：「需要当用户选择使用自己宠物的形象时能够自行输入宠物性格类型」。
#
# 三只预设立绘的性格是**固定的**（温柔 / 活泼 / 严格，`01` §2.1，`personality_key`
# 由 `preset_key` 反查）；换成自己的照片之后，它是什么性格只有用户知道 ——
# 所以设置页给一个输入框，存进 `personality_text`，卡片上标成气泡右上角的小角标。
#
# ⚠️ 这一组盯的仍然是"静默"那一类：
#   · 后端不返回 `personality_text` → 设置页每次打开都是空框，用户以为没保存 ✗
#   · 卡片不读 `personality_text` → 填了什么都不出现，功能等于不存在 ✗
#   - Trait badge must not occupy a layout row in the fixed-height card.


def test_the_pet_trait_is_typed_by_the_user_and_saved_through_put():
    """★ 性格是**用户打的字**：`PUT /pet/profile` 存、`GET` 回填、卡片读它（07 §3 v1.6）。"""
    from app.schemas.pet_profile import PERSONALITY_TEXT_MAX, PetProfileResponse

    settings_js = (FRONTEND / "js" / "settings.js").read_text("utf-8")
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")

    # 1) 响应里必须带 personality_text —— 少了它，设置页永远回填成空框
    assert "personality_text" in PetProfileResponse.model_fields, (
        "`GET /pet/profile` 不返回 `personality_text` ✗ —— 用户填过的性格每次打开设置页都消失"
    )

    # 2) 前端上限与后端**同值**（200）：不同的话，能打满、保存却 422
    assert f"const PET_TRAIT_MAX = {PERSONALITY_TEXT_MAX};" in settings_js, (
        "设置页的性格上限与后端 `PERSONALITY_TEXT_MAX` 不一致 ✗ —— "
        "用户在输入框里能打满 200 字，保存却 422（而且是点了保存才知道）"
    )

    # 3) 保存只发这一个字段（选角 / 名字不能被顺手清掉，`03` §2）
    assert re.search(r'put\("/pet/profile", \{ personality_text: \w+ \}\)', settings_js), (
        "设置页没有把性格存进 `/pet/profile` ✗ —— 输入框会变成「只在本地看着像存了」"
    )

    # 4) 只有「用自己照片」时才出现这一栏（预设立绘的性格是固定的）
    assert "if (hasPhoto) {" in settings_js and "traitInput.maxLength = PET_TRAIT_MAX" in settings_js, (
        "性格输入框没有按「有没有照片」开关 ✗ —— 用立绘的用户会看到一个填了也不生效的框"
    )

    # 5) 卡片真的读它
    assert "traitText = typeof data.personality_text" in pet_js, (
        "`pet.js` 没读 `personality_text` ✗ —— 填了性格，卡片上什么都不会出现"
    )


def test_the_trait_chip_never_grows_the_120px_card():
    """★ 角标用绝对定位 + `attr()`：不新增节点、不占高度（卡片固定 120px，`05` §6.1.1）。"""
    pet_js = (FRONTEND / "js" / "pet.js").read_text("utf-8")
    css = _read("style.css")

    chip = re.search(r"\.pet-say\[data-trait\]::after\s*\{(.*?)\}", css, re.S)
    assert chip, "性格角标的样式不见了 ✗ —— 用户填了性格，卡片上没有任何变化"
    body = chip.group(1)
    assert "content: attr(data-trait)" in body, (
        "角标不是从 `data-trait` 取的 ✗ —— 它不会跟着用户改的那句话变"
    )
    assert "position: absolute" in body, (
        'Trait badge must be absolutely positioned; it must not consume card layout space.'
    )

    assert re.search(r"\.pet-card\s*\{[^}]*\bheight:\s*120px", css), (
        'Card height must remain 120px; name, state and bubble layout depend on it.'
    )

    say = re.search(r"function renderSay\(\) \{(.*?)\n\}", pet_js, re.S)
    assert say, "`renderSay()` 不见了 ✗"
    assert "ui.say.dataset.trait = traitText" in say.group(1), (
        "`renderSay()` 没把性格写进 `data-trait` ✗ —— 角标永远不出现"
    )
    assert say.group(1).count("clearTrait();") >= 2, (
        "`renderSay()` 只在其中一个分支清了角标 ✗ —— 去掉照片 / 清空性格之后，"
        "旧的那句会一直挂在气泡上"
    )

    clear = re.search(r"function clearTrait\(\) \{(.*?)\n\}", pet_js, re.S)
    assert clear and "delete ui.say.dataset.trait" in clear.group(1), (
        "清空性格后没删 `data-trait` ✗ —— 设成空串也会命中 `[data-trait]` 选择器，角标照样显示"
    )




# ---------- 12. DDL 原生六档优先级与四象限契约 ----------


def test_deadline_schema_accepts_only_native_priority_values_zero_through_five():
    """DDL priority is a native 0–5 value; the frontend must not compress it."""
    import pytest
    from pydantic import ValidationError

    from app.schemas.deadline import DeadlineCreate, DeadlineUpdate

    for priority in range(6):
        created = DeadlineCreate(
            title="priority contract",
            due_at_local="2026-12-14T10:00",
            priority=priority,
        )
        updated = DeadlineUpdate(priority=priority)
        assert created.priority == priority
        assert updated.priority == priority

    for priority in (-1, 6):
        with pytest.raises(ValidationError):
            DeadlineCreate(
                title="invalid priority",
                due_at_local="2026-12-14T10:00",
                priority=priority,
            )
        with pytest.raises(ValidationError):
            DeadlineUpdate(priority=priority)


def test_ddl_pool_uses_all_six_native_priority_values_and_exact_quadrant_layout():
    pool_js = (FRONTEND / "js" / "ddl-pool.js").read_text("utf-8")
    assert re.search(r"const PRIORITY_LEVELS = \[0,\s*1,\s*2,\s*3,\s*4,\s*5\]", pool_js)
    assert "const HIGH_PRIORITY_MIN = 3" in pool_js
    assert "export function layout(" in pool_js
    assert "const PRIORITY_Y =" in pool_js
    assert "function urgencyFraction(item)" in pool_js
    assert "for (let round = 0; round < 36; round += 1)" not in pool_js
    assert "const minX =" not in pool_js
    assert "hooks.editDeadline(item)" in pool_js


def test_ddl_create_form_exposes_all_six_priorities_and_quadrant_axes():
    html = _read("index.html")
    pool_js = (FRONTEND / "js" / "ddl-pool.js").read_text("utf-8")

    priority_select = re.search(r'<select name="priority">(.*?)</select>', html, re.S)
    assert priority_select, "新增 DDL 表单缺少优先级选择框"
    values = re.findall(r'<option value="(\d+)"', priority_select.group(1))
    assert values == ["0", "1", "2", "3", "4", "5"]

    assert 'id="pool-water"' in html
    assert 'id="pool-fish-layer"' in html
    assert 'id="pool-checkin-dialog"' in html
    assert "优先级（0–5）" in pool_js


# ---------- Final review regressions: habit input, reminders and action lifecycle ----------


def test_sum_habit_input_is_an_increment_and_correction_is_explicit():
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")
    body = re.search(r"function habitControl\(item\) \{(.*?)\n\}", today_js, re.S)
    assert body, "habitControl() 不见了"
    code = body.group(1)
    assert 'const isSum = item.aggregation_mode === "sum"' in code
    assert 'if (isSum) input.value = ""' in code, "累计习惯不能预填已累计值作为本次增量"
    assert 'actionButton("更正今日记录"' in code
    assert "replace_existing: true" in code, "更正必须替换当天累计值，而不是再次累加"


def test_completed_habits_do_not_keep_the_single_reminder_in_pending_state():
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")
    body = re.search(r"export function hasPendingItems\(\) \{(.*?)\n\}", today_js, re.S)
    assert body, "hasPendingItems() 不见了"
    assert re.search(r"item\.active\s*&&\s*item\.met\s*!==\s*true", body.group(1)), (
        "已达标的习惯不应继续让顶部提醒显示为有待办"
    )


def test_cancelled_action_plan_steps_are_read_only():
    action_js = (FRONTEND / "js" / "action-center.js").read_text("utf-8")
    body = re.search(r"function stepButtons\(plan, step\) \{(.*?)\n\}", action_js, re.S)
    assert body, "stepButtons() 不见了"
    code = body.group(1)
    guard = code.find('if (plan.status === "cancelled")')
    pending_actions = code.find('if (step.status === "pending")')
    assert guard >= 0 and pending_actions > guard, "取消计划必须在构建步骤操作前进入只读分支"
    assert 'note.textContent = "计划已结束"' in code


def test_pomodoro_cancel_confirmation_matches_persisted_behavior():
    today_js = (FRONTEND / "js" / "today.js").read_text("utf-8")
    assert "已专注的时间仍会保留在时间轴和实际耗时中" in today_js
    assert "不会写入实际时间轴" not in today_js


def test_memory_view_uses_the_configured_companion_name():
    her_js = (FRONTEND / "js" / "her.js").read_text("utf-8")
    html = _read("index.html")
    assert 'get("/pet/profile")' in her_js
    assert 'querySelectorAll("[data-companion-name]")' in her_js
    assert 'data-companion-name' in html
    assert "糯米" not in her_js
