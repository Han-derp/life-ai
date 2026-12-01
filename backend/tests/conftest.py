import gc
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point every test at a fresh temp SQLite file, then bootstrap it.

    This must run before any `app.*` module is imported, so APP_DB_PATH is
    patched via env var + monkeypatching app.database.connection.DB_PATH,
    which is what every service module imports at call time.
    """
    tmp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(tmp_dir.name) / "test.db"
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    from app.database import connection

    monkeypatch.setattr(connection, "DB_PATH", db_path)

    from app.database.bootstrap import bootstrap_database

    bootstrap_database()

    yield db_path

    # SQLite (WAL mode) keeps -wal/-shm file handles open on Windows until
    # the connection and any lingering references are garbage collected.
    # Force a collection pass so TemporaryDirectory cleanup doesn't race
    # against the OS still holding a lock on test.db.
    gc.collect()
    tmp_dir.cleanup()


@pytest.fixture(autouse=True)
def isolated_llm_config(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """把模型路由钉在**文档默认值**上，不让开发者本机的 `.env` 影响测试。

    ⚠️ 这是真事故：用户在 `backend/.env` 里开了 `LLM_LOCAL_ONLY=true`
    （**那是正当用法**，界面上的模式开关就是写这一行），
    整套测试立刻红了 **34 条** —— 因为 `config` 是 import 时读**真实 `.env`** 的：

      · `provider_name_for("chat")` 变成 ollama（测试期待 deepseek）
      · 全本地模式禁止发图 → 20 条图片测试全红
      · 全本地模式禁止回退 → 5 条回退测试全红

    **测试不能依赖开发者的本机配置。** 想测全本地模式就在测试里自己
    monkeypatch（见 `tests/unit/test_local_only.py` 的 `local_only` fixture，
    它的 monkeypatch 在本 fixture 之后生效，所以仍然是 True ✓）。
    """
    from app.core import config
    from app.llm import factory

    monkeypatch.setattr(config, "LLM_LOCAL_ONLY", False)
    monkeypatch.setattr(config, "OLLAMA_MODEL", "qwen2.5:3b")
    for task, name in factory.DEFAULT_PROVIDER_BY_TASK.items():
        key = factory._ENV_KEY_BY_TASK[task]
        # ⚠️ 把 cryptic 的 AttributeError 换成**说清原因**的报错 ✓。
        # 2026-10-05：R15 加了 `deadline_breakdown` 任务，却忘了在 `config.py`
        # 加对应常量 ✗ → 这里抛 `AttributeError` → **整套 572 条测试全红** ✓，
        # 而报错本身完全没提"是哪两处没对齐" ✓。
        if not hasattr(config, key):
            raise AssertionError(
                f"factory 给任务 {task!r} 配了环境变量常量 {key}，"
                f"但 config.py 里没有它 ✗ —— 加任务要**两端一起改** ✓"
                "（factory 的三张表 + config.py 的常量）"
            )
        monkeypatch.setattr(config, key, name)

    # ⚠️ **访问密码也必须清掉** —— 这是同类事故的第二次 ✗：
    # 用户在 `.env` 里加了 `APP_PASSWORD`（给手机访问用 ✓ **那是正当用法**），
    # `config` 会加载 `.env` → 于是中间件把**所有** `client` 请求拦成 401 ✗
    # → 整套测试集体红 ✓。
    #
    # `auth.password()` 是**每次读 `os.environ`** ✓，所以这里删掉就够 ✓。
    # 想测密码：见 `tests/test_access_password.py` 的 `guarded` fixture ✓
    # （它在**本 fixture 之后**生效，所以仍然能设上 ✓）。
    monkeypatch.delenv("APP_PASSWORD", raising=False)

    # ⚠️⚠️ **档位级（tier）也必须钉住** —— 同类事故的**第四次** ✗（2026-10-05）
    #
    # 前三次：`LLM_LOCAL_ONLY` ✓、`APP_PASSWORD` ✓、`LLM_DEADLINE_BREAKDOWN_PROVIDER` ✓。
    # 这一次：用户在**设置页**把「硬核」档填成了 deepseek（**正当用法** ✓），
    # 于是 `.env` 里多了 `LLM_TIER_ANALYSIS_*` ✓ ——
    # `provider_name_for()` 的优先级是「**档位 > 任务 > 默认**」✓，
    # 只钉任务级根本挡不住 ✗ → 11 条红 ✓。
    #
    # 更糟的是：`extract` 因此解析成**云端** ✓ → `test_llm_fallback.py` 里那些
    # "本地失败要回退"的测试**真的打到了 DeepSeek 线上** ✗✗
    # （那次跑了 6 分 47 秒 ✓，还花了钱 ✓）。
    #
    # **测试必须与用户的本机配置完全隔离，而且绝不许联网。**
    # ⚠️ **档位读的是「环境变量」，不是 `config` 属性** ✗✓ —— 见 `config.tier_env()`：
    #     return (os.getenv(f"LLM_TIER_{tier.upper()}_{field}") or "").strip()
    # 所以这里必须用 **`setenv`** ✓。`setattr(config, ...)` 是个**没人读的假动作** ✗
    #（我第一版就写成了 setattr ✓ —— **任务级用 `config.X` ✓、档位级用环境变量 ✓**，
    #  两套机制不一致，这是个真陷阱 ✓，下一个接手的人一定会踩 ✓。）
    for tier in config.TIERS:
        prefix = f"LLM_TIER_{tier.upper()}_"
        monkeypatch.setenv(prefix + "PROVIDER", config.DEFAULT_TIER_PROVIDER[tier])
        # URL / Key / 模型也清掉：留着任何一个都可能让测试走真网络 ✗
        monkeypatch.setenv(prefix + "BASE_URL", "")
        monkeypatch.setenv(prefix + "API_KEY", "")
        monkeypatch.setenv(prefix + "MODEL", "")

    # ⚠️⚠️ **不要再用"丢弃端口"当断网闸** ✗✗（2026-10-05 试过 ✓，代价惨重 ✓）
    #
    # 我先后把 `DEEPSEEK_BASE_URL` / `OLLAMA_BASE_URL` 指到 `http://127.0.0.1:9` ✓，
    # 想法是"意外联网就立刻失败" ✓ —— 结果 **`127.0.0.1:9` 不是拒绝，是黑洞** ✗✓：
    #
    #   · 只加 DeepSeek 那道 → 套件从 **2:13** 变成 **6:14** ✗（撞上的测试等满 60s 超时 ✓）
    #   · 再加 Ollama 那道 → 变成 **12 小时 16 分** ✗✗
    #     （`pytest --durations=10` 实测：单条测试的 setup **33100 秒** ✓✓）
    #
    # **结论** ✓：要挡网络，得挡在**打桩那一层** ✗（让测试显式 mock ✓），
    # 不能靠"改地址" ✓ —— 那只会把"快失败"变成"**慢挂起**" ✗。
    # 完整证据见 `TODO.md` 的 G19 ✓。

    # 实例缓存按 (provider, 模型) 存，配置一变就要清 —— 否则会拿到上一个测试的实例
    factory.reset_cache()
    yield
    factory.reset_cache()


@pytest.fixture
def client(isolated_database: Path):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
