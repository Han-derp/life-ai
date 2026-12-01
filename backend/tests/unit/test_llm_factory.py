"""MODEL_USAGE_SPEC §1.1 / §1.3：Provider 工厂与 Ollama 的两个坑。

这个文件锁住三件**光靠读代码保证不了**的事：

1. 任务 → provider 的映射**就是** §1.1 那张表（不是"看起来差不多"）
2. Ollama 的 ``num_ctx`` **每次都显式传**——不传会静默截断，而且没人会报警
3. ``json_mode=True`` 时确实带了 ``format: "json"``（解码层强制 JSON）
"""

import json

import httpx
import pytest

from app.core import config
from app.core.exceptions import DomainValidationError
from app.llm import factory, ollama
from app.llm.deepseek import DeepSeekProvider
from app.llm.ollama import OllamaProvider


@pytest.fixture(autouse=True)
def clean_cache():
    factory.reset_cache()
    yield
    factory.reset_cache()


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=self)


def _capture_ollama_post(monkeypatch, payload: dict | None = None) -> list[dict]:
    """换掉 ollama 的 httpx.post，并记录它收到的请求体。"""
    seen: list[dict] = []

    def fake_post(url, json=None, timeout=None):
        seen.append({"url": url, "json": json, "timeout": timeout})
        return _FakeResponse(
            payload if payload is not None else {"message": {"content": "好的"}}
        )

    monkeypatch.setattr(ollama.httpx, "post", fake_post)
    return seen


def _capture_deepseek_post(monkeypatch, content: str = "{}") -> list[dict]:
    seen: list[dict] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append(json)
        return _FakeResponse({"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr("app.llm.deepseek.httpx.post", fake_post)
    return seen


def _deepseek_with_key(monkeypatch) -> DeepSeekProvider:
    # `api_key` 现在是 property（每次调用实时读 config），
    # 所以要用 monkeypatch 改 config，而不是往实例上塞属性。
    monkeypatch.setattr(config, "DEEPSEEK_API_KEY", "test-key")
    return DeepSeekProvider()


# ---------- 分工表（§1.1，不得更改） ----------


def test_task_mapping_matches_the_spec():
    # ⚠️ 2026-10-05 起 `extract` **也是 deepseek** ✓ ——
    # 用户拍板："云端和本地就两个完全分开" ✓（云端模式 = 全云端 ✓）。
    # "完全本机"靠 `LLM_LOCAL_ONLY=true` ✓，不是靠这一档 ✗。
    expected = {
        "chat": "deepseek",
        "impression": "deepseek",
        "review": "deepseek",
        "vision": "deepseek",
        "extract": "deepseek",
    }

    for task, provider_name in expected.items():
        assert factory.provider_name_for(task) == provider_name, task


def test_extract_follows_the_analysis_tier(monkeypatch):
    """★ 2026-10-05 起 `extract` **默认走云端** ✓（用户拍板"云端和本地完全分开" ✓）。

    它跟随「硬核」档 ✓ —— 把那一档填成本地，它才在本地跑 ✓。
    ⚠️ **全本地模式**（`LLM_LOCAL_ONLY=true`）下所有任务强制 ollama ✓，
    见 `tests/unit/test_local_only.py` ✓。
    """
    assert isinstance(factory.get_provider("extract"), DeepSeekProvider)

    monkeypatch.setenv("LLM_TIER_ANALYSIS_PROVIDER", "ollama")
    factory.reset_cache()

    assert isinstance(factory.get_provider("extract"), OllamaProvider)


def test_chat_gets_a_deepseek_provider():
    assert isinstance(factory.get_provider("chat"), DeepSeekProvider)


def test_unknown_task_raises():
    with pytest.raises(DomainValidationError):
        factory.get_provider("summarize")


def test_env_can_switch_a_task(monkeypatch):
    """§5.3 判据：把「陪聊」档改成 ollama，聊天就走本地。

    ⚠️ **2026-10-05 修正**：原来改的是**任务级**的 `LLM_CHAT_PROVIDER` ✗ ——
    档位系统上线后「**档位优先于任务**」✓，而 `chat` 属于 `roleplay` 档 ✓
    → 改任务级**一点用都没有** ✗（这正是这两条测试变红的原因 ✓）。
    现在改**档位级**的 `LLM_TIER_ROLEPLAY_PROVIDER` ✓。

    ⚠️ 档位读的是**环境变量**（`config.tier_env()` ✓）→ 用 `setenv` ✓ 不是 `setattr` ✗。
    """
    monkeypatch.setenv("LLM_TIER_ROLEPLAY_PROVIDER", "ollama")

    assert isinstance(factory.get_provider("chat"), OllamaProvider)


def test_unknown_provider_name_raises(monkeypatch):
    monkeypatch.setenv("LLM_TIER_ROLEPLAY_PROVIDER", "gpt")

    with pytest.raises(DomainValidationError):
        factory.get_provider("chat")


def test_the_same_provider_instance_is_reused():
    """复用是必须的：`last_usage` 要能跨调用读到，S2 面板依赖它。"""
    assert factory.get_provider("chat") is factory.get_provider("chat")


def test_vision_uses_its_own_model_slot(monkeypatch):
    monkeypatch.setattr(config, "DEEPSEEK_VISION_MODEL", "vision-model-x")

    assert factory.get_provider("vision").model == "vision-model-x"


# ---------- Ollama 的两个坑 ----------


def test_num_ctx_is_always_sent(monkeypatch):
    """不传就会静默截断（Ollama 默认 2048）——这是最危险的一个坑。"""
    seen = _capture_ollama_post(monkeypatch)

    ollama.OllamaProvider().chat([{"role": "user", "content": "在吗"}])

    assert seen[0]["json"]["options"]["num_ctx"] == config.OLLAMA_NUM_CTX


def test_json_mode_sets_format_json(monkeypatch):
    seen = _capture_ollama_post(monkeypatch)

    ollama.OllamaProvider().chat(
        [{"role": "user", "content": "抽取"}], json_mode=True
    )

    assert seen[0]["json"]["format"] == "json"


def test_json_mode_is_absent_by_default(monkeypatch):
    seen = _capture_ollama_post(monkeypatch)

    ollama.OllamaProvider().chat([{"role": "user", "content": "在吗"}])

    assert "format" not in seen[0]["json"]


def test_ollama_usage_is_normalised(monkeypatch):
    """Ollama 的字段名和 DeepSeek 不同，上层要能统一读。"""
    _capture_ollama_post(
        monkeypatch,
        {"message": {"content": "好的"}, "prompt_eval_count": 30, "eval_count": 12},
    )
    provider = ollama.OllamaProvider()

    provider.chat([{"role": "user", "content": "在吗"}])

    assert provider.last_usage == {
        "prompt_tokens": 30,
        "completion_tokens": 12,
        "total_tokens": 42,
    }


def test_ollama_unavailable_when_not_running(monkeypatch):
    """§5.4 的回退判断靠它：Ollama 没起 → available False → 换云端。"""

    def fake_get(url, timeout=None):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(ollama.httpx, "get", fake_get)

    assert ollama.OllamaProvider().available is False


def test_ollama_available_when_running(monkeypatch):
    monkeypatch.setattr(
        ollama.httpx, "get", lambda url, timeout=None: _FakeResponse({})
    )

    assert ollama.OllamaProvider().available is True


# ---------- DeepSeek 的两项扩展（§1.3） ----------


def test_deepseek_json_mode_sets_response_format(monkeypatch):
    seen = _capture_deepseek_post(monkeypatch)

    _deepseek_with_key(monkeypatch).chat(
        [{"role": "user", "content": "抽取"}], json_mode=True
    )

    assert seen[0]["response_format"] == {"type": "json_object"}


def test_deepseek_json_mode_is_absent_by_default(monkeypatch):
    seen = _capture_deepseek_post(monkeypatch)

    _deepseek_with_key(monkeypatch).chat([{"role": "user", "content": "在吗"}])

    assert "response_format" not in seen[0]


def test_deepseek_vision_blocks_pass_through(monkeypatch):
    """视觉不需要额外代码：content block 原样进请求体。"""
    seen = _capture_deepseek_post(monkeypatch, content="识别结果")

    blocks = [
        {"type": "text", "text": "转成文字，只输出表格内容"},
        {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64,AAA", "detail": "low"},
        },
    ]

    result = _deepseek_with_key(monkeypatch).chat(
        [{"role": "user", "content": blocks}]
    )

    assert seen[0]["messages"][0]["content"] == blocks
    assert result == "识别结果"
