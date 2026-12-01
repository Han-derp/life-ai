from abc import ABC, abstractmethod
from collections.abc import Iterator


class LLMProvider(ABC):
    """模型提供方（DEVELOPMENT_PLAN v2.0 · MODEL_USAGE_SPEC §1.3）。

    **同步实现。** 现有 service 层全是同步的，所以这里不引入 async，
    也不引入 `openai` SDK（见 MODEL_USAGE_SPEC §6）——那是较大改动且无收益。

    注意 ``messages`` 的类型是 ``list[dict]`` 而不是 ``list[dict[str, str]]``：
    视觉要把 ``content`` 换成 block 数组（§3.1），值不再是纯字符串。
    """

    #: 供日志 / 回退记录使用的短名。子类必须覆盖。
    #: 回退到云端时要把"实际是谁答的"说清楚，所以这个不能省。
    name = "unknown"

    @abstractmethod
    def chat(
        self,
        messages: list[dict],
        temperature: float | None = None,
        json_mode: bool = False,
    ) -> str:
        """一次性对话。

        ``json_mode=True`` 表示**要求严格 JSON**（记忆抽取用）：
        Ollama 侧会在解码层强制（``format: "json"``），
        比"调模型 → 解析失败 → 再 repair 一次"可靠得多。
        """
        raise NotImplementedError

    @property
    def available(self) -> bool:
        """能力探测：没配 Key / 本地服务没起时返回 ``False``。

        供 §5.4 的回退判断使用。默认 ``True``——不是每个 provider 都要凭据。
        """
        return True

    def build_image_message(self, text: str, data_url: str) -> dict | None:
        """构造一条**带图片**的 user 消息。**认不得图片就返回 ``None``。**

        ⚠️ 这是设计裁决 Q5 的形状：**不在 `LLMProvider` 上抽象
        "统一的多模态消息"** —— 抽象只把差异藏起来、不消除它，
        而且以后两边 API 一变要改两处转换。所以**形状的知识留在知道形状的那一层**：
        DeepSeek 返回 OpenAI 的 block 数组，认不得图片的 provider 老实说 ``None``。

        ⚠️ 默认 ``None`` 是**有意的安全默认**：宁可少一张图，
        也不要发一个对方解析不了的请求 ✗。

        真实事故（用户实测 400）：本地模式下，历史里那条带图的消息
        被按 **OpenAI 形状**发给了 Ollama ——
        `cannot unmarshal array into ... content of type string`，整个对话直接失败 ✗。

        ⚠️ **刻意不是 `@abstractmethod`**：测试里的 FakeProvider 是鸭子类型的，
        加抽象方法会把它们全打挂（见 `chat_stream` 的同款注释）。
        所以调用方用 ``getattr(provider, "build_image_message", None)``。
        """
        return None

    def chat_stream(
        self,
        messages: list[dict],
        temperature: float | None = None,
    ) -> Iterator[str]:
        """流式输出（S6）。

        **默认实现退化成"一次性吐出整段"**：这样所有已有 provider 都不必改，
        测试里的 FakeProvider 也不会因为新增抽象方法而失败
        （它们是鸭子类型的，加 abstractmethod 会直接把它们打挂）。
        真正的逐字流式由具体 provider 覆盖 —— 见 ``DeepSeekProvider.chat_stream``。
        """
        yield self.chat(messages, temperature)
