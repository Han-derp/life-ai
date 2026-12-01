"""`factory.cloud_provider()` 必须**真的能被调用** ✓。

## 为什么单独开一个文件

2026-10-05 的一次文档审计发现它里面有个 `NameError` ✗ ——
函数体引用了本模块**没有导入**的 `DeepSeekProvider` ✓
（别名只定义在 `app/llm/deepseek.py` 的末尾 ✓）。

它能活那么久，靠两个巧合 ✓：

1. **Python 3.14 的注解延迟求值** ✓ → 返回注解那一行不炸 ✗
2. **所有用到它的测试都把它 monkeypatch 掉了** ✗ → 从没真调用过 ✓

而它正是「本地模型起不来 → **回退云端**」那条路 ✓ ——
**回退本身会崩** ✗，比不回退更糟 ✓。

⚠️ **所以这个文件里不许出现 `monkeypatch.setattr(factory, "cloud_provider", ...)`** ✗。
"""

from app.core import config
from app.llm import factory
from app.llm.deepseek import OpenAICompatProvider


def test_cloud_provider_really_runs(client):
    """★ **别替换它** ✗ —— 直接调一次 ✓。

    构造 provider 对象**不联网、也不需要 Key** ✓（Key 是在真正发请求时才查的 ✓）。
    """
    provider = factory.cloud_provider()

    assert provider is not None
    assert isinstance(provider, OpenAICompatProvider)


def test_it_is_cached_not_rebuilt(client):
    """同一个 (provider, 模型) 只建一次 ✓ —— 别每次回退都新起一个 ✓。"""
    assert factory.cloud_provider() is factory.cloud_provider()


def test_it_ignores_the_task_routing(client, monkeypatch):
    """★ 回退的语义是「**换到云端**」✓ —— 不能被 `LLM_CHAT_PROVIDER` 又绕回本地 ✗。

    否则"回退"就变成**原地打转** ✓（本地起不来 → 回退到本地 ✗）。
    """
    monkeypatch.setattr(config, "LLM_CHAT_PROVIDER", "ollama")
    factory.reset_cache()

    assert isinstance(factory.cloud_provider(), OpenAICompatProvider)
