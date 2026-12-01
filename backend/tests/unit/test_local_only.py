"""全本地模式（设计裁决 Q1★ / R-4）：**绝不回退云端**。

为什么这是一条硬规则，而不是一个偏好：

> 回退发生在**失败**时，而失败往往是"后台的、你看不见的"。
> 主动联系的 prompt 里装着完整记忆和历史 ——
> 一次回退 = 后台把全部内容悄悄上传 ✗。

所以这个模式下：**要么本地成功，要么明确失败**。
"""

import pytest

from app.core import config
from app.core.exceptions import DomainValidationError, ExternalServiceError
from app.llm import factory


@pytest.fixture
def local_only(monkeypatch):
    monkeypatch.setattr(config, "LLM_LOCAL_ONLY", True)
    factory.reset_cache()
    yield
    factory.reset_cache()


class _DeadOllama:
    """Ollama 没启动。"""

    name = "ollama"
    available = False
    last_usage = None

    def chat(self, messages, temperature=None, json_mode=False):
        raise AssertionError("Ollama 不可用时不该被调用")


class _BrokenOllama:
    """Ollama 启动了，但调用失败。"""

    name = "ollama"
    available = True
    last_usage = None

    def chat(self, messages, temperature=None, json_mode=False):
        raise ExternalServiceError("Ollama 调用失败：超时")


# ---------- 分派被强制 ----------


def test_tests_run_in_cloud_mode_by_default(client):
    """**密封性护栏**：测试不受开发者 `.env` 里 `LLM_LOCAL_ONLY` 的影响。

    没有这条，用户开了全本地模式（正当用法）之后测试会红一片 ——
    真的发生了：34 条 ✗。详见 `tests/conftest.py` 的 `isolated_llm_config`。
    """
    assert factory.local_only() is False


def test_local_only_forces_ollama_for_every_task(local_only):
    for task in factory.TASKS:
        assert factory.provider_name_for(task) == "ollama"


def test_cloud_mode_still_follows_the_env(monkeypatch):
    """没开全本地时，逐任务分派照旧（这是云端模式的基础）。"""
    monkeypatch.setattr(config, "LLM_LOCAL_ONLY", False)

    # ⚠️ 2026-10-05 起这里也是 deepseek ✓（用户拍板：云端模式 = 全云端 ✓）
    assert factory.provider_name_for("extract") == "deepseek"
    assert factory.provider_name_for("chat") == "deepseek"


# ---------- 不回退 ----------


def test_local_only_never_falls_back_when_ollama_is_down(
    local_only, monkeypatch
):
    """★ 这是 R-4 的核心：不能出现"偷偷换云端"。"""
    monkeypatch.setattr(factory, "get_provider", lambda task: _DeadOllama())

    def forbid_cloud():
        raise AssertionError("全本地模式下碰了 cloud_provider() ✗")

    monkeypatch.setattr(factory, "cloud_provider", forbid_cloud)

    with pytest.raises(ExternalServiceError) as error:
        factory.chat_with_fallback("extract", [{"role": "user", "content": "原话"}])

    assert "不会回退云端" in str(error.value)


def test_local_only_never_falls_back_when_the_call_fails(
    local_only, monkeypatch
):
    monkeypatch.setattr(factory, "get_provider", lambda task: _BrokenOllama())
    monkeypatch.setattr(
        factory,
        "cloud_provider",
        lambda: pytest.fail("全本地模式下碰了 cloud_provider() ✗"),
    )

    with pytest.raises(ExternalServiceError):
        factory.chat_with_fallback("extract", [{"role": "user", "content": "原话"}])


def test_local_only_still_works_when_ollama_is_healthy(local_only, monkeypatch):
    """不回退 ≠ 不能用。本地好的时候照常工作。"""

    class _Good:
        name = "ollama"
        available = True
        last_usage = None

        def chat(self, messages, temperature=None, json_mode=False):
            return "好的"

    monkeypatch.setattr(factory, "get_provider", lambda task: _Good())

    text, provider_name = factory.chat_with_fallback(
        "extract", [{"role": "user", "content": "原话"}]
    )

    assert (text, provider_name) == ("好的", "ollama")


# ---------- 图片：本地模式也收图了（Ollama 有自己的形状） ----------


def test_local_only_accepts_images(client, local_only, monkeypatch):
    """★ 这里原来断言的是**驳回**（"本地视觉还没接"）✗。

    现在 `OllamaProvider.build_image_message()` 会构造 Ollama 自己的形状
    （`content` 是字符串 + `images` 是裸 base64）✓ ——
    所以本地模式能收图了，驳回没有理由了。
    用一个视觉模型全包聊天和看图，靠的就是这一条 ✓。
    """
    from app.services import chat_service

    class _Local:
        name = "ollama"
        available = True
        last_usage = None

        def chat(self, messages, temperature=None, json_mode=False):
            return "嗯。"

    monkeypatch.setattr(chat_service, "_provider", _Local())

    result = chat_service.send_chat(
        "这是什么？",
        image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
        "CAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
    )

    assert result["user_message"]["metadata"]["image"]["mime"] == "image/png"
