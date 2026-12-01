"""运行时设置（在网页里配置 API Key 与模型）。

**Key 不进数据库。** 这是用户明确的要求 —— 密钥只留在 `backend/.env`。
所以这里的"保存"就是**改 .env 文件本身**，外加同步更新内存里的 config。

为什么必须同步内存：`config` 是 import 时读的环境变量。
只改文件的话，当前进程仍拿着旧值（甚至旧 Key），用户会以为保存失败、
然后反复保存。所以保存后立刻把新值写回 `os.environ` 与 `config` 模块属性，
配合 provider 侧的动态 property（`DeepSeekProvider.api_key` 等），
**不需要重启**。

⚠️ 路径通过 :func:`env_path` 动态取（`config.ENV_PATH`），
这样测试可以把它换成临时文件 —— 否则测试会写到用户的真实 `.env` 上。
"""

import os
from pathlib import Path

from app.core import config
from app.core.exceptions import DomainValidationError, ExternalServiceError

# 已停用的模型名。**必须拦住**：填进去只会得到"模型不存在"，
# 而那个报错完全看不出问题在哪（参 MODEL_USAGE_SPEC §0）。
DEAD_MODELS = ("deepseek-chat", "deepseek-reasoner")

# 界面上推荐的选项。不限制只填这两个 —— 万一出了新模型，改这里就能用。
RECOMMENDED_MODELS = ("deepseek-flash", "deepseek-v4-pro")

# 允许通过网页修改的键（白名单，避免误写别的配置）
WRITABLE_KEYS = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_MODEL",
    "LLM_LOCAL_ONLY",
    "OLLAMA_MODEL",
)

#: 全本地模式的开关（设计裁决 Q1★ / R-4）
LOCAL_ONLY_KEY = "LLM_LOCAL_ONLY"


def env_path() -> Path:
    return Path(config.ENV_PATH)


def read_env_file() -> str:
    path = env_path()
    return path.read_text(encoding="utf-8") if path.exists() else ""


def update_env_file(updates: dict[str, str]) -> None:
    """就地更新 .env，**保留原有的注释、空行与顺序**。

    命中的行只换值；.env 里没有的键追加到末尾。

    已知限制：`KEY=value  # 行尾注释` 这种写法的行尾注释会丢。
    当前 .env 里没有这样的行，所以先不处理。
    """
    remaining = dict(updates)
    out: list[str] = []

    for line in read_env_file().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out.append(line)
            continue

        key = stripped.split("=", 1)[0].strip()
        if key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)

    if remaining:
        if out and out[-1].strip():
            out.append("")
        out.extend(f"{key}={value}" for key, value in remaining.items())

    env_path().write_text("\n".join(out) + "\n", encoding="utf-8")


def _apply_runtime(updates: dict[str, str]) -> None:
    """把新值同步进当前进程。**这是"不用重启"的关键一步。**"""
    for key, value in updates.items():
        import os

        os.environ[key] = value

    if "DEEPSEEK_API_KEY" in updates:
        # provider 侧是 property，每次调用实时读它
        config.DEEPSEEK_API_KEY = updates["DEEPSEEK_API_KEY"].strip()

    if "DEEPSEEK_MODEL" in updates:
        model = updates["DEEPSEEK_MODEL"].strip()
        config.DEEPSEEK_MODEL = model
        # 界面上只有"一个模型"的概念，所以三个槽位一起跟随。
        # （vision 目前未实现；若以后要单独指定视觉模型，这里要改。）
        config.DEEPSEEK_CHAT_MODEL = model
        config.DEEPSEEK_VISION_MODEL = model

    if LOCAL_ONLY_KEY in updates:
        # ⚠️ **这一项和别的不同：改完之后 provider 实例还是旧的。**
        # `chat_service` / `proactive` 在 import 时就把 provider 抓在手里了，
        # 所以界面必须告诉用户"**要重启后端**"，
        # 不能像 API Key 那样说"立即生效"（那是骗人 ✗）。
        value = (updates[LOCAL_ONLY_KEY] or "").strip().lower()
        config.LLM_LOCAL_ONLY = value in ("1", "true", "yes", "on")

    if "OLLAMA_MODEL" in updates:
        # ⚠️ 同样**需要重启**：`chat_service._provider` 是 import 时抓的实例。
        config.OLLAMA_MODEL = updates["OLLAMA_MODEL"].strip()


def installed_ollama_models() -> list[str]:
    """本机**已经下载好**的 Ollama 模型名（走 `/api/tags`）。取不到就返回空。

    界面上的换模型必须从这个列表里挑 —— 否则用户填一个没 pull 过的名字，
    只会得到一句难懂的报错（和当初 `deepseek-chat` 那次一模一样 ✗）。
    """
    import httpx

    try:
        response = httpx.get(
            f"{config.OLLAMA_BASE_URL.rstrip('/')}/api/tags",
            timeout=3.0,
        )
        response.raise_for_status()
        models = response.json().get("models") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []

    names = [
        str(item.get("name") or "").strip()
        for item in models
        if isinstance(item, dict)
    ]
    return sorted(name for name in names if name)


def _tier_status() -> dict:
    """三档（roleplay / analysis / vision）的当前配置。

    ⚠️ **绝不回显 Key 全文**，只给尾 4 位 —— 和 `DEEPSEEK_API_KEY` 同一条规矩 ✓。
    """
    out: dict = {}
    for tier in config.TIERS:
        value = config.tier_config(tier)
        key = value["api_key"]
        out[tier] = {
            "provider": value["provider"],
            "base_url": value["base_url"],
            "model": value["model"],
            "api_key_configured": bool(key),
            "api_key_hint": f"…{key[-4:]}" if len(key) >= 4 else "",
            # 这一档是"自己填了"还是"沿用 DeepSeek 那套"。
            # 界面必须能说清楚 —— 否则用户以为改了、其实没改 ✗。
            "customized": any(
                config.tier_env(tier, field)
                for field in ("PROVIDER", "BASE_URL", "API_KEY", "MODEL")
            ),
        }
    return out


def status() -> dict:
    """当前配置。**绝不回显 Key 全文。**"""
    from app.llm import factory

    key = config.DEEPSEEK_API_KEY
    return {
        "api_key_configured": bool(key),
        # 只给尾 4 位：够用来确认"填的是哪一把"，不足以泄漏
        "api_key_hint": f"…{key[-4:]}" if len(key) >= 4 else "",
        "model": config.DEEPSEEK_CHAT_MODEL,
        "base_url": config.DEEPSEEK_BASE_URL,
        "recommended_models": list(RECOMMENDED_MODELS),
        "providers": {task: factory.provider_name_for(task) for task in factory.TASKS},
        # 全本地模式（Q1★/R-4）：所有任务强制本地 + 绝不回退云端。
        # 界面靠它显示"这一条会去哪"的常驻状态（Q3.3）。
        "local_only": factory.local_only(),
        # 访问密码：只说"有没有设" ✓ —— **绝不回显** ✓（和 API Key 同一条规矩 ✓）
        "password_enabled": bool((os.getenv("APP_PASSWORD") or "").strip()),
        "tiers": _tier_status(),
        "ollama": {
            "base_url": config.OLLAMA_BASE_URL,
            "model": config.OLLAMA_MODEL,
        },
        "ollama_models": installed_ollama_models(),
        "env_path": str(env_path()),
    }


def save(
    api_key: str | None = None,
    model: str | None = None,
    local_only: bool | None = None,
    ollama_model: str | None = None,
    tiers: dict | None = None,
    app_password: str | None = None,
) -> dict:
    updates: dict[str, str] = {}

    if api_key is not None and api_key.strip():
        updates["DEEPSEEK_API_KEY"] = api_key.strip()

    if model is not None and model.strip():
        chosen = model.strip()
        if chosen in DEAD_MODELS:
            raise DomainValidationError(
                f"`{chosen}` 已停用，填进去只会得到「模型不存在」。"
                f"请改用 {'、'.join(RECOMMENDED_MODELS)}。"
            )
        updates["DEEPSEEK_MODEL"] = chosen

    if local_only is not None:
        updates[LOCAL_ONLY_KEY] = "true" if local_only else "false"

    if ollama_model is not None and ollama_model.strip():
        chosen_local = ollama_model.strip()
        # 只允许挑**本机已经装好的**。否则用户会得到一句难懂的报错，
        # 而且不知道问题在"没 pull"（和 deepseek-chat 那次同一类坑 ✗）。
        installed = installed_ollama_models()
        if installed and chosen_local not in installed:
            raise DomainValidationError(
                f"本机没有 `{chosen_local}`。已装的是：{'、'.join(installed)}。"
                f"先在命令行跑 `ollama pull {chosen_local}`。"
            )
        updates["OLLAMA_MODEL"] = chosen_local

    if tiers:
        # 三档表单。**只写传进来的字段** —— 传空字符串表示"恢复回落"，
        # 所以空串也算一次有效改动（用户可能就是想清掉自己填的那份 ✓）。
        for tier, fields in tiers.items():
            if tier not in config.TIERS:
                raise DomainValidationError(
                    f"不认识的档：{tier}（可选：{'、'.join(config.TIERS)}）"
                )
            for field in ("provider", "base_url", "api_key", "model"):
                if field not in fields:
                    continue
                value = str(fields[field] or "").strip()
                if (
                    field == "provider"
                    and value
                    and value.lower() not in ("deepseek", "openai", "ollama")
                ):
                    raise DomainValidationError(
                        f"不认识的 provider：{value}"
                        "（可选：deepseek（=任意 OpenAI 兼容接口）、ollama）"
                    )
                updates[f"LLM_TIER_{tier.upper()}_{field.upper()}"] = value

    if app_password is not None:
        # ⚠️ 和 `api_key` **不一样**：这里**空串是有效改动**（= 清除密码 ✓），
        # 因为界面上有一个明确的「清除」按钮 ✓ —— 而 api_key 的"留空"是"不改" ✓。
        clean_password = app_password.strip()
        if clean_password and len(clean_password) < 6:
            raise DomainValidationError(
                "访问密码至少要 6 位 —— 它保护的是你**全部的记忆** ✓。"
            )
        updates["APP_PASSWORD"] = clean_password

    if not updates:
        raise DomainValidationError("没有要保存的内容。")

    update_env_file(updates)
    _apply_runtime(updates)

    # vision / 别的任务槽位可能在缓存里拿着旧模型名
    from app.llm import factory

    factory.reset_cache()
    return status()


def test_connection() -> dict:
    """真的发一次最小请求。

    这是**唯一**能确认"Key 与模型名都对"的办法 ——
    用户最初遇到的就是"模型不存在"，而那个错只在真发请求时才出现。
    """
    from app.llm import factory

    provider = factory.get_provider("chat")
    if not provider.available:
        return {"ok": False, "detail": "还没有填 API Key。"}

    try:
        reply = provider.chat(
            [{"role": "user", "content": "只回复两个字：可用"}],
            temperature=0,
        )
    except ExternalServiceError as exc:
        return {"ok": False, "detail": str(exc)[:400]}

    return {
        "ok": True,
        "reply": reply[:80],
        "model": provider.model,
        "usage": provider.last_usage,
    }
