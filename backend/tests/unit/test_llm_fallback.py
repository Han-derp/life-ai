"""MODEL_USAGE_SPEC §5.4：extract 失败要自动回退云端，而且**必须留痕**。

回退逻辑本身不难，难的是它**必须被记录下来**：
本地那一档的全部价值就是"这一步的原话不出本机"，
回退到云端等于那些原话上云了。日志是这个取舍唯一的对外痕迹。

（`TODO.md` 里记了一条：只写日志可能不够——用户不会去翻日志。
但那是设计窗口要决定的事，这里先把机制和留痕做对。）
"""

import logging

import pytest

from app.core.exceptions import ExternalServiceError
from app.llm import factory
from app.llm.deepseek import DeepSeekProvider
from app.llm.ollama import OllamaProvider


@pytest.fixture(autouse=True)
def clean_cache():
    factory.reset_cache()
    yield
    factory.reset_cache()


class _Stub:
    name = "stub"
    available = True
    last_usage = None

    def __init__(self, text: str = "云端结果"):
        self.text = text
        self.calls: list[dict] = []

    def chat(self, messages, temperature=None, json_mode=False):
        self.calls.append({"messages": messages, "json_mode": json_mode})
        return self.text


def _local_extract(monkeypatch, *, available: bool = True, text: str = "本地结果") -> None:
    """让 extract 的本地 provider 变成可控的。

    ⚠️ **必须显式把「硬核」档设成本地** ✗✓ —— 因为 2026-10-05 起
    `DEFAULT_TIER_PROVIDER["analysis"]` 已经是 `deepseek` 了 ✓
    （用户要的"云端和本地完全分开" ✓）。

    不设的话：`extract` 会解析成**云端** ✓ → 这个文件里所有"本地失败要回退"的测试
    都会走进"本来就是云端"那条分支 ✗ → **真的去请求线上接口** ✓
    （踩过：那次跑了 6 分 47 秒 ✓，还花了钱 ✓）。

    ⚠️ 档位读的是**环境变量**（`config.tier_env()` ✓），所以要 `setenv` ✓ 不是 `setattr` ✗。
    """
    monkeypatch.setenv("LLM_TIER_ANALYSIS_PROVIDER", "ollama")
    factory.reset_cache()

    monkeypatch.setattr(OllamaProvider, "available", property(lambda self: available))

    def fake_chat(self, messages, temperature=None, json_mode=False):
        if not available:  # pragma: no cover - 调用方不该走到这里
            raise AssertionError("不可用时不该被调用")
        return text

    monkeypatch.setattr(OllamaProvider, "chat", fake_chat)


def _capture_cloud(monkeypatch, text: str = "云端结果") -> _Stub:
    stub = _Stub(text)
    monkeypatch.setattr(factory, "cloud_provider", lambda: stub)
    return stub


def _messages() -> list[dict]:
    return [{"role": "user", "content": "我下个月要考试，有点慌"}]


# ---------- 正常路径 ----------


def test_local_provider_is_used_when_it_works(monkeypatch):
    _local_extract(monkeypatch, text="本地抽取结果")
    cloud = _capture_cloud(monkeypatch)

    text, provider_name = factory.chat_with_fallback("extract", _messages())

    assert text == "本地抽取结果"
    assert provider_name == "ollama"
    assert cloud.calls == []  # 没用到云端 → 原话没出本机


def test_json_mode_is_forwarded(monkeypatch):
    """抽取要的是严格 JSON，回退时这个标志不能丢。"""
    _local_extract(monkeypatch, available=False)
    cloud = _capture_cloud(monkeypatch)

    factory.chat_with_fallback("extract", _messages(), json_mode=True)

    assert cloud.calls[0]["json_mode"] is True


# ---------- 两条回退路径 ----------


def test_falls_back_when_ollama_is_not_running(monkeypatch):
    """路径一：能力探测失败（Ollama 没启动）。"""
    _local_extract(monkeypatch, available=False)
    cloud = _capture_cloud(monkeypatch, text="云端抽取结果")

    text, provider_name = factory.chat_with_fallback("extract", _messages())

    assert text == "云端抽取结果"
    assert len(cloud.calls) == 1
    assert provider_name == "stub"


def test_falls_back_when_the_local_call_fails(monkeypatch):
    """路径二：调用本身失败（超时 / 5xx）。"""
    # ⚠️ 必须把「硬核」档设成本地 ✓ —— 否则 `extract` 默认走云端 ✗，
    # 这条测试就会走进"本来就是云端"那条分支 ✓（真的打线上接口 ✗，踩过 ✓）。
    monkeypatch.setenv("LLM_TIER_ANALYSIS_PROVIDER", "ollama")
    monkeypatch.setattr(OllamaProvider, "available", property(lambda self: True))

    def boom(self, messages, temperature=None, json_mode=False):
        raise ExternalServiceError("Ollama 超时")

    monkeypatch.setattr(OllamaProvider, "chat", boom)
    cloud = _capture_cloud(monkeypatch)

    text, _ = factory.chat_with_fallback("extract", _messages())

    assert text == "云端结果"
    assert len(cloud.calls) == 1


# ---------- 留痕（这是这个文件存在的主要理由） ----------


def test_fallback_is_logged_as_a_warning(monkeypatch, caplog):
    _local_extract(monkeypatch, available=False)
    _capture_cloud(monkeypatch)

    with caplog.at_level(logging.WARNING, logger="app.llm.factory"):
        factory.chat_with_fallback("extract", _messages())

    assert any("回退云端" in record.message for record in caplog.records)
    # 必须说清楚代价，而不只是"回退了"
    assert any("原话会离开本机" in record.message for record in caplog.records)


def test_fallback_after_failure_is_also_logged(monkeypatch, caplog):
    # ⚠️ 必须把「硬核」档设成本地 ✓ —— 否则 `extract` 默认走云端 ✗，
    # 这条测试就会走进"本来就是云端"那条分支 ✓（真的打线上接口 ✗，踩过 ✓）。
    monkeypatch.setenv("LLM_TIER_ANALYSIS_PROVIDER", "ollama")
    monkeypatch.setattr(OllamaProvider, "available", property(lambda self: True))

    def boom(self, messages, temperature=None, json_mode=False):
        raise ExternalServiceError("Ollama 超时")

    monkeypatch.setattr(OllamaProvider, "chat", boom)
    _capture_cloud(monkeypatch)

    with caplog.at_level(logging.WARNING, logger="app.llm.factory"):
        factory.chat_with_fallback("extract", _messages())

    assert any("调用失败" in record.message for record in caplog.records)


def test_no_warning_when_nothing_falls_back(monkeypatch, caplog):
    _local_extract(monkeypatch)
    _capture_cloud(monkeypatch)

    with caplog.at_level(logging.WARNING, logger="app.llm.factory"):
        factory.chat_with_fallback("extract", _messages())

    assert caplog.records == []


# ---------- 云端任务不该"回退到自己" ----------


def test_cloud_task_does_not_fall_back_to_itself(monkeypatch):
    """`chat` 本来就是云端：失败就让它失败，别拿同一个 provider 再打一次。"""

    def boom(self, messages, temperature=None, json_mode=False):
        raise ExternalServiceError("云端挂了")

    monkeypatch.setattr(DeepSeekProvider, "chat", boom)
    cloud = _capture_cloud(monkeypatch)

    with pytest.raises(ExternalServiceError):
        factory.chat_with_fallback("chat", _messages())

    assert cloud.calls == []


def test_fallback_failure_propagates(monkeypatch):
    """回退也失败时必须抛出去，不许静默吞掉——否则"记住你说的话"会静默失效。"""
    _local_extract(monkeypatch, available=False)

    class _Broken(_Stub):
        def chat(self, messages, temperature=None, json_mode=False):
            raise ExternalServiceError("云端也挂了")

    monkeypatch.setattr(factory, "cloud_provider", lambda: _Broken())

    with pytest.raises(ExternalServiceError):
        factory.chat_with_fallback("extract", _messages())
