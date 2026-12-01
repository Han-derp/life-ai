"""按任务分派 provider（MODEL_USAGE_SPEC §1.1 的地基）。

**这是"分工只改 `.env` 就能调整"的实现。**
业务代码问的是"我要一个 ``extract`` 用的 provider"，不是"我要 DeepSeek"。

| 任务 | 默认 provider | 模型 |
|---|---|---|
| `chat` | deepseek | deepseek-flash |
| `impression` | deepseek | deepseek-flash |
| `review` | deepseek | deepseek-flash |
| `vision` | deepseek | deepseek-flash |
| `extract` | **deepseek** | deepseek-flash |

⚠️ **不要按"哪个模型更聪明"去改这张表。** 分工的依据是两条实测结论：
**隐私边界**（唯一读完整原话的 `extract` 跑在哪一档）和
**首字延迟**（本地 chat 64.6s，见 MODEL_USAGE_SPEC §2）。

⚠️ **2026-10-05：`extract` 的默认从 ollama 改成了 deepseek** ✗✓ ——
用户拍板「**云端和本地就两个完全分开**」✓（云端模式 = 全云端 ✓）。
**"完全本机"从此靠 `LLM_LOCAL_ONLY=true`** ✓（那时所有档强制 ollama ✓ 且任何路径都不回退 ✓）。

⚠️ 这**推翻了 `MODEL_USAGE_SPEC` 里"extract 跑在本机"那句** ✗ ——
已记进 `PROJECT_STATUS.md` 的"设计窗口待办" ✓（那份文档是最高真相来源之一 ✓，
要由设计窗口追认 ✓）。详见 `TODO.md` 的 G17 ✓。

`get_provider()` 每次都读 `config`，所以：
- 改 `.env` + 重启即生效
- 测试里可以直接 monkeypatch 配置项（不必重载模块）
"""

import logging

from app.core import config
from app.core.exceptions import DomainValidationError, ExternalServiceError
from app.llm.base import LLMProvider
from app.llm.deepseek import OpenAICompatProvider
from app.llm.ollama import OllamaProvider

logger = logging.getLogger(__name__)

TASKS = ("chat", "extract", "impression", "review", "vision", "deadline_breakdown")

# ⚠️ 这张表是**兜底**：每个任务都有档位（`config.TASK_TIER` ✓），
# 实际生效的是 `DEFAULT_TIER_PROVIDER` ✓ —— 但**这里也必须保持一致** ✗，
# 否则下一个读代码的人会以为"extract 是本地" ✓
#（2026-10-05 差点就被它误导 ✓）。
DEFAULT_PROVIDER_BY_TASK = {
    "chat": "deepseek",
    # 2026-10-05 起和 `analysis` 档一致 ✓（用户拍板：云端模式 = 全云端 ✓）
    "extract": "deepseek",
    "impression": "deepseek",
    "review": "deepseek",
    "vision": "deepseek",
    # R15：DDL 拆解**同步** → 走云端（不能是 ollama，那是 60 秒 ✓）
    "deadline_breakdown": "deepseek",
}

_ENV_KEY_BY_TASK = {
    "chat": "LLM_CHAT_PROVIDER",
    "extract": "LLM_EXTRACT_PROVIDER",
    "impression": "LLM_IMPRESSION_PROVIDER",
    "review": "LLM_REVIEW_PROVIDER",
    "vision": "LLM_VISION_PROVIDER",
    "deadline_breakdown": "LLM_DEADLINE_BREAKDOWN_PROVIDER",
}

#: 回退目标。刻意写死——回退的语义就是"换到云端"。
CLOUD_PROVIDER_NAME = "deepseek"

# 同一个 (provider, 模型) 复用同一个实例。
# **必须复用**：`last_usage` 要能跨调用读到，S2 面板的"本次缓存命中"依赖它。
_instances: dict[tuple[str, str], LLMProvider] = {}


def reset_cache() -> None:
    """清掉实例缓存。给测试用——生产不需要。"""
    _instances.clear()


def local_only() -> bool:
    """**全本地模式**（设计裁决 Q1★ / R-4）。

    读的是 ``config.LLM_LOCAL_ONLY``（每次读，测试可以直接 monkeypatch）。
    """
    return bool(getattr(config, "LLM_LOCAL_ONLY", False))


def provider_name_for(task: str) -> str:
    """这个任务实际会用哪个 provider。

    优先级（高 → 低）：

    1. **全本地模式** → 一律 ollama ✓（`local_only()`）
    2. **这一档的配置** → 界面上的三行表单写的就是它 ✓
    3. 旧的逐任务 `.env`（`LLM_<TASK>_PROVIDER`）→ 文档默认值 ✓

    **第 2、3 条的顺序是刻意的**：档里填了就以档为准 ✓，
    没填就回落到今天的行为 —— 所以老配置不用改一行 ✓。
    """
    if task not in TASKS:
        raise DomainValidationError(
            f"不认识的任务标识：{task}（可选：{'、'.join(TASKS)}）"
        )
    if local_only():
        return "ollama"

    tier = config.TASK_TIER.get(task)
    if tier:
        from_tier = config.tier_env(tier, "PROVIDER")
        if from_tier:
            return from_tier.lower()

    configured = getattr(config, _ENV_KEY_BY_TASK[task], "") or ""
    return configured.strip().lower() or DEFAULT_PROVIDER_BY_TASK[task]


def get_provider(task: str) -> LLMProvider:
    """取得某个任务该用的 provider。"""
    name = provider_name_for(task)

    if name == "ollama":
        key = ("ollama", config.OLLAMA_MODEL)
        if key not in _instances:
            _instances[key] = OllamaProvider(model=config.OLLAMA_MODEL)
        return _instances[key]

    if name in ("deepseek", "openai"):
        # **通用 OpenAI 兼容接口。** 三档（roleplay / analysis / vision）
        # 各有自己的 base_url / key / model —— provider 读的是**档**，不是任务 ✓。
        #
        # ⚠️ 实例缓存的 key 里必须带上 tier：两个档用同一个模型名时，
        # 不带 tier 就会共用实例，而实例上的 `last_usage` 会串 ✗。
        tier = config.TASK_TIER.get(task)
        model = None
        if task == "vision" and not config.tier_env("vision", "MODEL"):
            # 旧行为：vision 有独立的模型槽位。档里填了模型就以档为准 ✓。
            model = config.DEEPSEEK_VISION_MODEL

        key = ("openai", f"{tier}:{model or 'default'}")
        if key not in _instances:
            _instances[key] = OpenAICompatProvider(model=model, tier=tier)
        return _instances[key]

    raise DomainValidationError(
        f"不认识的 provider：{name}（任务 {task}）。可选：deepseek、ollama。"
    )


class _CurrentProvider:
    """**永远指向"当前配置"**的 provider 代理。

    ## 它解决什么

    `chat_service` / `proactive` / `baseline` / `deadline_service` / `review_service`
    都在 **import 时**抓了一个 provider 实例 ✗ —— 于是"在设置里换模型 / 换模式"
    必须**重启后端**才生效，界面只能老实写一句"请重启" ✓（很烦 ✓）。

    让它们改抓这个**代理**之后：代理每次调用都去问 `get_provider()`
    （= 当前配置 + 当前实例缓存 ✓），所以 `settings_service.save()` 里那次
    `reset_cache()` 之后**立刻生效** ✓✓。

    ⚠️ 刻意**不**让 `get_provider()` 本身返回代理 —— 测试里有
    `isinstance(factory.get_provider("chat"), DeepSeekProvider)` 这类断言 ✗，
    换了就全断 ✓。
    """

    __slots__ = ("_task",)

    def __init__(self, task: str) -> None:
        self._task = task

    @property
    def _target(self) -> LLMProvider:
        return get_provider(self._task)

    def __getattr__(self, name: str):
        return getattr(self._target, name)


def current_provider(task: str) -> LLMProvider:
    """给**长期持有** provider 的模块用（`chat_service` / `proactive` / …）。

    返回代理而不是实例 —— 见 `_CurrentProvider`：这样"改设置"不用重启 ✓。
    """
    return _CurrentProvider(task)  # type: ignore[return-value]


def cloud_provider() -> OpenAICompatProvider:
    """云端 provider（回退用）。

    刻意**不走任务分派**：回退的语义就是"换到云端"，
    不能被 ``LLM_CHAT_PROVIDER`` 又绕回本地 —— 那样"回退"会变成原地打转。

    ⚠️ **这里曾经藏着一个 `NameError`** ✗（2026-10-05 由文档审计发现 ✓）：
    函数体和返回注解写的是 `DeepSeekProvider` ✓，而本模块**只导入了
    `OpenAICompatProvider`** ✗（那个别名定义在 `deepseek.py` 末尾 ✓）。

    它能活这么久，靠两个巧合 ✓：

    1. **Python 3.14 的注解是延迟求值的** ✓ → 注解那一行没炸 ✗
    2. **所有测试都把它 monkeypatch 掉了** ✗ → 从来没被真正调用过 ✓

    而它正是「本地模型起不来 → **回退云端**」那条路 ✓ ——
    也就是说：**回退本身会崩** ✗，比不回退更糟 ✓。
    回归测试见 `tests/unit/test_cloud_provider.py` ✓（那个文件明确**不许替换它** ✓）。
    """
    key = ("deepseek", config.DEEPSEEK_CHAT_MODEL)
    if key not in _instances:
        _instances[key] = OpenAICompatProvider(model=config.DEEPSEEK_CHAT_MODEL)
    return _instances[key]


def chat_with_fallback(
    task: str,
    messages: list[dict],
    temperature: float | None = None,
    json_mode: bool = False,
) -> tuple[str, str]:
    """带云端回退的一次性对话（§5.4）。返回 ``(文本, 实际用的 provider 名)``。

    两条回退路径都要覆盖：

    1. **能力探测失败** —— Ollama 没启动（``available`` 为 ``False``）
    2. **调用失败** —— 超时 / 5xx / 返回不可解析（``ExternalServiceError``）

    为什么必须有回退：``extract`` 走本地是**隐私上**的选择，
    但不该因为 Ollama 没起，就让"记住你说的话"这件事整个失效。

    ⚠️ **回退是有代价的，而且必须留痕。** 本地那一档的全部价值就是
    "这一步的原话不出本机"；回退到云端等于那些原话上云了。
    所以这里必定记 warning —— 它是这个取舍唯一的对外痕迹。

    （TODO.md 里记了一条：只写日志可能不够，
    用户不会去翻日志。见"§5.4 的披露方式"。）
    """
    provider = get_provider(task)

    if local_only():
        # ★ 全本地模式：**绝不回退云端**（设计裁决 Q1★ / R-4）。
        #
        # 为什么这是硬规则而不是偏好：回退发生在**失败**时，而失败往往是
        # "后台的、你看不见的"。主动联系的 prompt 里装着完整记忆和历史 ——
        # 一次回退就是后台全量上传 ✗。
        # 这个模式下：要么本地成功，要么**明确失败**。
        if not provider.available:
            raise ExternalServiceError(
                "全本地模式：本地模型（Ollama）没有在运行，这一步不会回退云端。"
                "启动 Ollama 后重试，或到设置里切回云端模式。"
            )
        return (
            provider.chat(messages, temperature=temperature, json_mode=json_mode),
            provider.name,
        )

    if provider.name == CLOUD_PROVIDER_NAME:
        # 它本来就是云端：没有"回退"这回事，失败了就让它失败，
        # 不要拿同一个 provider 再打一次。
        return (
            provider.chat(messages, temperature=temperature, json_mode=json_mode),
            provider.name,
        )

    if provider.available:
        try:
            return (
                provider.chat(messages, temperature=temperature, json_mode=json_mode),
                provider.name,
            )
        except ExternalServiceError as exc:
            logger.warning(
                "任务 %s 的 %s 调用失败，回退云端（原话会离开本机）：%s",
                task,
                provider.name,
                exc,
            )
    else:
        logger.warning(
            "任务 %s 的 %s 不可用，回退云端（原话会离开本机）",
            task,
            provider.name,
        )

    fallback = cloud_provider()
    return (
        fallback.chat(messages, temperature=temperature, json_mode=json_mode),
        fallback.name,
    )
