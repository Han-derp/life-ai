# Life AI

一个 **local-first 的私人生活管理 + AI 伴侣**。
日程、DDL、习惯、番茄、时间轴是她的现实依据；记忆库让她记得住你；但 **AI 只读 + 建议，从不直接改你的数据**。

> **第一次用、想直接用起来** → 读 **[USER_GUIDE.md](USER_GUIDE.md)** ✓
> **要改代码 / 接手开发** → 读 **[PROJECT_STATUS.md](PROJECT_STATUS.md)** ✓
> 这一份 README 只做"是什么 + 怎么跑"。

---

## 能干什么

| | |
|---|---|
| **现实** | 日程 · DDL（可拆解子任务）· 习惯（boolean/numeric/duration/time，四种聚合）· 番茄钟 · 实际时间轴 |
| **记忆** | 原话 → 事实（观察）→ 判断（印象）三层；**没出处就不许记** ✓；判断可被反驳但**永不删除**；FTS5 检索 |
| **她** | 人格文件（界面上能改）· 行为规则 · **主动联系**（到点开口，或"我注意到……"式基线提醒）· 每日复盘 |
| **聊天** | 流式逐字输出 · 图片理解（云端原生 / 本地走 OCR）· 编辑·删除·回滚·重新生成 |
| **接入** | OpenAI 兼容端点 `/v1/chat/completions`（给 AIRI 桌宠用）· 手机/平板可访问 |
| **数据在你手里** | 全部关系导出（JSON）· 一键完整备份（ZIP）· **记忆导入**（把别处记下的事实贴进来） |
| **隐私** | 默认云端 · **一键切全本地**（Ollama）· **访问密码**（局域网/远程访问时必需） |

⚠️ **默认是云端模式**：你的每句话 + 记忆 + 今天的数据都会发给模型服务商 ✓。
这一点 `USER_GUIDE.md` §5 写得**没有任何修饰** ✓ —— 先读那一节再决定怎么用。

---

## 怎么跑（Windows）

```powershell
# ① 一次性的环境准备
cd C:\Users\19362\Desktop\life-ai-v1-complete\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env      # 然后在 .env 里填 DEEPSEEK_API_KEY

# ② 以后每次启动：直接双击项目根目录的 启动.bat ✓
#    （手动等价写法：）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 浏览器：`http://127.0.0.1:8000` ✓（接口文档在 `/docs` ✓）
- ⚠️ **必须 `--host 0.0.0.0`** ✗（不是 `127.0.0.1` ✗）—— 否则**手机连不上** ✓
- 手机 / 外网访问：见 `USER_GUIDE.md` §7 ✓

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest              # 当前 615 条全绿
.\.venv\Scripts\python.exe -m scripts.smoke_test  # schema 版本自检（当前 v11）
```

> 条数会随功能变 ✓ —— **以 `pytest` 的实际输出为准** ✓。

## 设计原则

1. 数据库保存事实。
2. 工作流决定什么时候发生什么。
3. AI 解释事实并提出建议。
4. 用户决定哪些建议成为新的事实。
5. Plan 与 Reality **永久分离**。

**加一条最要紧的** ✓：6. **AI 只读** —— 它从不直接改你的生活数据 ✓（所有"落地"都要你点确认 ✓）。

---

## 文档地图

| 文件 | 给谁 | 说明 |
|---|---|---|
| **[USER_GUIDE.md](USER_GUIDE.md)** | 使用者 | 功能、隐私实情、花费、备份、排错、已知限制 |
| **[PROJECT_STATUS.md](PROJECT_STATUS.md)** | 开发者 | 架构、文件地图、不变量、机制、测试纪律、红线 |
| **[ACCEPTANCE.md](ACCEPTANCE.md)** | 开发者 | 动手验收步骤（含 AIRI 联调） |
| **[TODO.md](TODO.md)** | 开发者 | **实现状态的唯一真相来源**（按日期追加） |
| `docs/` | 设计窗口 | 设计过程存档 —— ⚠️ **进度信息可能落后于代码** ✗ |
