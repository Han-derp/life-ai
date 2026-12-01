import os
from pathlib import Path

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BACKEND_DIR / ".env"
load_dotenv(ENV_PATH)


def _resolve_db_path(raw: str | None) -> Path:
    if not raw:
        return BACKEND_DIR / "storage" / "app.db"
    path = Path(raw)
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return path.resolve()


APP_TIMEZONE = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
APP_DB_PATH = _resolve_db_path(os.getenv("APP_DB_PATH"))

# S3：默认启用人格，对应 backend/personas/<name>/persona.md。
# 运行时可被 app_settings 里的 'persona' 覆盖（应用内切换不需要重启、不需要改 .env）。
# 2026-10-05：默认人格换成「行动搭档」（companion）—— 不是人物 ✓（见 AI_COMPANION_REDESIGN.md）。
PERSONA = os.getenv("PERSONA", "companion")

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
# ⚠️ `deepseek-chat` / `deepseek-reasoner` 已停用（docs/MODEL_USAGE_SPEC.md §0）。
# 默认值也必须跟着改：默认值里留着死名字，会在 .env 缺这一行时静默 400。
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
DEEPSEEK_TEMPERATURE = float(os.getenv("DEEPSEEK_TEMPERATURE", "1.0"))
DEEPSEEK_TIMEOUT_SECONDS = float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "60"))

# S1 起：system prompt 各块（persona + rules + today）共用一个总预算，
# 超预算时按优先级整块丢弃，不再按字符硬切。
# 旧的 CONTEXT_PERSONA_BUDGET / CONTEXT_TODAY_BUDGET 分段预算已废弃（仅被字符硬切使用）。
# ⚠️ **2026-10-05：2000 → 3000** ✗✓
#
# 为什么：人格文件涨到 **2053 token** ✓（用户扩写过 ✓），
# 而**人格与规则是"最后丢、绝不丢"的** ✓ → 2000 的预算**光人格就爆了** ✗✓
# → `assemble()` 里**记忆和今天的数据会全被丢掉** ✗
#（实测被 `test_now_is_not_sent_to_model` 抓到 ✓ —— 当地日期没了 ✓，
#  也就是说她**不知道今天是几号** ✓）。
#
# 实测占用 ≈ **2873** ✓（persona 2053 + rules 495 + memory 220 + today 105 ✓）→ 3000 装得下 ✓。
#
# ⚠️ 它**只管 `assemble()`** ✓ —— 聊天真正走的是 `plan_context()` + `CONTEXT_TOTAL_BUDGET`（4000 ✓）✓。
CONTEXT_SYSTEM_BUDGET = int(os.getenv("CONTEXT_SYSTEM_BUDGET", "3000"))
CONTEXT_RECENT_CHAT_BUDGET = int(os.getenv("CONTEXT_RECENT_CHAT_BUDGET", "2000"))
# S2 起：system 块 + 最近聊天共用一个总预算，面板底部显示"合计 / 预算"。
CONTEXT_TOTAL_BUDGET = int(os.getenv("CONTEXT_TOTAL_BUDGET", "4000"))

# S8 主动联系。默认开着，但**第一次 tick 在一个完整间隔之后**
# （见 scheduler.runner），所以短命进程——尤其是测试——不会被波及。
PROACTIVE_ENABLED = os.getenv("PROACTIVE_ENABLED", "true").strip().lower() not in {
    "0",
    "false",
    "no",
}
PROACTIVE_TICK_SECONDS = int(os.getenv("PROACTIVE_TICK_SECONDS", "300"))

# ---------- 模型分工（docs/MODEL_USAGE_SPEC.md 是唯一依据，不要自行改分工） ----------

# 云端模型。deepseek-flash 支持视觉，且缓存命中后近乎免费；
# deepseek-chat / deepseek-reasoner 已停用（§0）。
# 下面两个具体槽位默认都跟随 DEEPSEEK_MODEL，所以 .env 里仍只需一行（§1.2）。
DEEPSEEK_CHAT_MODEL = os.getenv("DEEPSEEK_CHAT_MODEL", DEEPSEEK_MODEL)
DEEPSEEK_VISION_MODEL = os.getenv("DEEPSEEK_VISION_MODEL", DEEPSEEK_MODEL)

# 本地模型：只给 extract 用（§1.1）。qwen2.5vl:7b 是"可选回退"，不是默认（§3.2）。
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
# ❗ 必须显式设：Ollama 默认只有 2048，超出会**静默截断**（§1.2）
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
# 本地抽取慢，超时放宽（§1.2）
OLLAMA_TIMEOUT_SECONDS = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "300"))

# 按任务分派的开关（§1.2）：改这里 + 重启即生效，业务代码一行都不用动。
LLM_CHAT_PROVIDER = os.getenv("LLM_CHAT_PROVIDER", "deepseek")
LLM_EXTRACT_PROVIDER = os.getenv("LLM_EXTRACT_PROVIDER", "ollama")
LLM_IMPRESSION_PROVIDER = os.getenv("LLM_IMPRESSION_PROVIDER", "deepseek")
LLM_REVIEW_PROVIDER = os.getenv("LLM_REVIEW_PROVIDER", "deepseek")
LLM_VISION_PROVIDER = os.getenv("LLM_VISION_PROVIDER", "deepseek")
# R15：DDL 拆解独立成任务（它**同步** ✓ 所以走云端 ✓）。
#
# ⚠️ 加一个任务要**三处一起改**：`factory` 的三张表（TASKS /
# DEFAULT_PROVIDER_BY_TASK / _ENV_KEY_BY_TASK）+ **这里的一行常量** ✓。
# 漏了这里会让 `conftest` 的 autouse fixture 在**每个测试的 setup** 阶段崩 ✗
# → **整套测试全红** ✓（2026-10-05 真发生过一次 ✓）。
LLM_DEADLINE_BREAKDOWN_PROVIDER = os.getenv(
    "LLM_DEADLINE_BREAKDOWN_PROVIDER", "deepseek"
)

#: **全本地模式**（设计裁决 Q1★ / R-4）。
#:
#: 打开之后：**所有任务**强制走本地，并且**任何路径都不许回退云端**。
#: 由界面的模式开关写进 `.env` —— **需要重启**（provider 实例是 import 时建的）。
#:
#: 为什么"不回退"是硬规则：回退发生在**失败**时，而失败是后台的、
#: 你看不见的。主动联系的 prompt 里装着完整记忆和历史，
#: 一次回退 = 后台把全部内容悄悄上传 ✗。
LLM_LOCAL_ONLY = (os.getenv("LLM_LOCAL_ONLY", "false") or "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# ---------- 模型频道（三档） ----------
#
# 用户要求：把任务按"需要什么能力"分档，然后在界面上**自己填**想用的模型。
#
#   roleplay（要人格一致性）→ chat / 主动联系 / 每日回顾
#   analysis（要听话、严格 JSON、不编造）→ 记忆抽取 / 印象归纳
#   vision（要多模态）        → 图片识别
#
# ⚠️ **每一档都是"可选覆盖"**：留空就沿用 `DEEPSEEK_*` 那套。
# 所以现有配置和 500+ 条测试的行为**一个字节都不变** ✓ ——
# 这是刻意的：新增能力不该改默认行为。
TASK_TIER = {
    "chat": "roleplay",
    "proactive": "roleplay",
    "review": "roleplay",
    # ⚠️ DDL 拆解也是**同步**的（用户点一下就在等结果 ✓）——
    # 所以它必须和 `chat` 一档，**绝不能落到 analysis（本地）**✗：
    # 本地一次 60 秒起步，同步任务选它等于让用户干等 ✓。
    # 独立任务名的意义是：以后有人改"聊天用什么模型"时，
    # **不会把它静默拖成 60 秒** ✗（设计裁决 R15 ✓）。
    "deadline_breakdown": "roleplay",
    "extract": "analysis",
    "impression": "analysis",
    "vision": "vision",
}

TIERS = ("roleplay", "analysis", "vision")

#: 各档的默认 provider。
#:
#: ⚠️ **2026-10-05 改过：`analysis` 从 `ollama` 改成 `deepseek`** ✗✓
#:
#: 用户的原话是「**云端和本地就两个完全分开**」✓ ——
#: 所以**云端模式下连记忆抽取也上云** ✓，不再有"聊天上云、抽取留本机"这种半本地状态 ✗。
#:
#: **代价说清楚**（这是一次**隐私默认值**的变更 ✓，不是配置调整 ✗）：
#: 新装的人**默认**会把原话发给模型服务商 ✓ —— 这正是原来那条注释所依赖的假设
#: （"唯一读完整原话的那一步不出本机"）被**用户本人**明确作废的部分 ✓。
#:
#: **"完全本机"仍然是 `LLM_LOCAL_ONLY=true`** ✓ —— 那个开关会把所有档强制成 ollama ✓，
#: 且任何路径都**不回退云端** ✓。想要隐私用那个开关 ✓，**不要指望这一档** ✗。
DEFAULT_TIER_PROVIDER = {
    "roleplay": "deepseek",
    "analysis": "deepseek",
    "vision": "deepseek",
}


def tier_env(tier: str, field: str) -> str:
    """某一档的原始配置值（空字符串 = 没设，走回落）。"""
    return (os.getenv(f"LLM_TIER_{tier.upper()}_{field}") or "").strip()


def tier_config(tier: str) -> dict:
    """某一档**解析后**的接口配置。**每次读** —— 界面保存后立刻生效 ✓。

    留空的字段回落到 `DEEPSEEK_*`，所以老配置不用改一行就能继续跑 ✓。
    """
    provider = tier_env(tier, "PROVIDER") or DEFAULT_TIER_PROVIDER.get(
        tier, "deepseek"
    )
    return {
        "provider": provider.lower(),
        "base_url": tier_env(tier, "BASE_URL") or DEEPSEEK_BASE_URL,
        "api_key": tier_env(tier, "API_KEY") or DEEPSEEK_API_KEY,
        "model": tier_env(tier, "MODEL") or DEEPSEEK_CHAT_MODEL,
    }
