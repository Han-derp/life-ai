# Life AI（分享版）

一个**跑在你自己电脑上**的生活助手：日程、DDL、习惯、番茄钟、时间轴、每周复盘、长期记忆，
外加一个「行动搭档」—— 你告诉它想做什么，它结合你今天的真实安排，给出**一个能动手的下一步**。

数据全部在本地，**不上云**（只有 AI 请求会发到你配的模型服务）。

---

## 三步跑起来（Windows）

1. **装 Python 3.11 或更高**
   下载：https://www.python.org/downloads/
   ⚠️ 安装时**一定要勾上** "Add python.exe to PATH"

2. **双击 `启动.bat`**
   第一次会自动创建 `.venv` 并安装依赖，大约 1–2 分钟（别关窗口）。

3. 浏览器打开 **http://127.0.0.1:8000**

> **想用聊天 / 让 AI 出方案**，还需要一个 Key：
> 去 https://platform.deepseek.com 拿一个 API key →
> 打开 `backend/.env`，把 `DEEPSEEK_API_KEY=` 后面填上 → 关掉窗口重新双击 `启动.bat`。
>
> **不填 Key 也能用**：日程、DDL、习惯、番茄、时间轴、统计全都正常，
> 只是聊天和 AI 方案会提示「AI 未配置」。

---

## 数据在哪

全部在 `backend/storage/`：

| 路径 | 内容 |
|---|---|
| `app.db` | 你的全部数据（一个 SQLite 文件，想备份就复制它） |
| `images/` | 聊天里发过的图片 |
| `backups/` | 设置页导出的备份 ZIP |

⚠️ **删掉 `backend/storage/` = 回到全新状态**，谨慎。
备份与恢复都在**设置页**。

---

## 手机也能用

- **同一个 Wi-Fi**：手机上访问 `http://<电脑的局域网 IP>:8000`
- **不在同一个网络**：用 Tailscale 之类的组网工具
- 设置页可以设一个**访问密码** ✓ —— 设了之后打开就要登录（建议手机访问时设上）

---

## 出问题对照表

| 现象 | 原因 / 怎么办 |
|---|---|
| 双击闪退 / 提示 Python | 没装 Python，或没勾 "Add to PATH" |
| 端口 10048 | 已经有一个在跑，先关掉旧窗口 |
| 页面写「AI 未配置」 | `backend/.env` 里没填 `DEEPSEEK_API_KEY` |
| 想让 AI 走本地模型 | 装 Ollama → `.env` 里 `LLM_LOCAL_ONLY=true` + 设置页把档位改成「本地」 |
| 想彻底重来 | 关掉程序 → 删 `backend/storage/` → 再启动 |

---

## 文档

| 文件 | 给谁看 |
|---|---|
| `USER_GUIDE.md` | **用户**：每个功能怎么用、隐私实情、备份排错 |
| `PROJECT_STATUS.md` | **开发者**：架构、不变量、机制、红线、待办 |
| `README.md` | 项目概览与技术栈 |

## 目录

```text
life-ai/
├── 启动.bat              ← 双击这个
├── .env.example          ← 配置模板（第一次运行会复制成 backend/.env）
├── backend/
│   ├── app/              ← 后端（FastAPI）
│   ├── personas/         ← 人格文件（默认是「行动搭档」）
│   ├── frontend/         ← 前端（零构建的 HTML + ES modules）
│   ├── tests/            ← 测试
│   ├── scripts/          ← 冒烟测试等
│   ├── requirements.txt
│   └── .env              ← 第一次运行自动生成，填你的 Key
└── 文档（见上表）
```

## 想改代码

先读 `PROJECT_STATUS.md` ✓ —— 里面有分层规则、项目不变量、以及这个项目踩过的坑。
跑测试：

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
```
