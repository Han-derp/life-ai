"""本地 Ollama provider（MODEL_USAGE_SPEC §1.1：``extract`` 走这里）。

**为什么 ``extract`` 必须本地**：它要读**每一句原话**，是隐私最敏感的一步；
而且它是**异步**的，慢 60 秒无所谓。
于是隐私边界成立：**完整聊天记录永不出本机**，
离开本机的只有【提炼后的记忆摘要】+【你刚打的那一句】。

两个容易踩的坑，都在这里堵掉：

1. **``num_ctx`` 必须显式传。** Ollama 默认只有 2048，超出会**静默截断**——
   抽取结果看起来"正常"，但漏掉了后半段原话，而没人会报警。
2. ``json_mode=True`` 时传 ``format: "json"``，让它在**解码层**强制 JSON。

⚠️ ``available`` 会真的去 ping 一次本地服务（短超时）。
这是有意的：§5.4 的回退就是靠它判断"Ollama 没起 → 换云端"。
"""

import httpx

from app.core.config import (
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_TIMEOUT_SECONDS,
)
from app.core.exceptions import ExternalServiceError
from app.llm.base import LLMProvider

# 探测本地服务时的超时。必须短：它挂在"要不要回退"的关键路径上。
AVAILABILITY_TIMEOUT_SECONDS = 2.0


def _ms(nanoseconds) -> int:
    """Ollama 的时长字段是**纳秒**。缺字段/类型不对返回 0 ——
    计量出问题不该把整次请求搞崩。"""
    try:
        return int(int(nanoseconds) / 1_000_000)
    except (TypeError, ValueError):
        return 0


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, model: str | None = None) -> None:
        self.base_url = OLLAMA_BASE_URL.rstrip("/")
        self.model = model or OLLAMA_MODEL
        self.num_ctx = OLLAMA_NUM_CTX
        # 与 DeepSeekProvider 同形，方便上层统一读"最近一次用量"。
        # Ollama 的字段名不一样（prompt_eval_count / eval_count），这里归一化。
        self.last_usage: dict | None = None

    def build_image_message(self, text: str, data_url: str) -> dict | None:
        """Ollama 的形状：``content`` 还是**字符串**，图片单独放 ``images``。

        ⚠️ 这是它和 OpenAI 最大的差别。它**不接受** block 数组 ——
        真事故：历史里那条带图的消息按 OpenAI 形状发过来，
        整个请求直接 400（`cannot unmarshal array into ... content of type string` ✗）。

        ⚠️ 图片要的是**裸 base64**，不能带 `data:image/png;base64,` 前缀 ✓。

        用 `qwen2.5vl:7b` 这种视觉模型时它就能看图；
        配纯文本模型时 Ollama 会忽略 `images`（不会报错 ✓）——
        那种情况由设置页标出来（"这个模型看不见图"），而不是在这里拦 ✓。
        """
        if not data_url:
            return None

        payload = data_url.split(",", 1)[-1].strip()
        if not payload:
            return None

        return {"role": "user", "content": text, "images": [payload]}

    @property
    def available(self) -> bool:
        try:
            response = httpx.get(
                f"{self.base_url}/api/tags",
                timeout=AVAILABILITY_TIMEOUT_SECONDS,
            )
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    def chat(
        self,
        messages: list[dict],
        temperature: float | None = None,
        json_mode: bool = False,
    ) -> str:
        options: dict = {"num_ctx": self.num_ctx}
        if temperature is not None:
            options["temperature"] = temperature

        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if json_mode:
            # 在解码层强制 JSON，而不是事后 repair
            payload["format"] = "json"

        try:
            response = httpx.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=OLLAMA_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            data = response.json()

            prompt_tokens = int(data.get("prompt_eval_count") or 0)
            completion_tokens = int(data.get("eval_count") or 0)

            usage = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            }

            # 三个耗时只有 Ollama 会给（纳秒 → 毫秒）。**有才加** ——
            # 保持 last_usage 的基础形状和云端一致，否则读它的地方都要各自判空。
            #
            # ⚠️ 它们是判断"本地聊天到底能不能用"的**唯一证据**：
            # `prompt_ms`（提示词处理）如果随对话继续**不增长**，
            # 说明前缀 KV 缓存生效 —— 那"每句 60 秒"就只是**第一条**的代价。
            for key, field in (
                ("load_ms", "load_duration"),
                ("prompt_ms", "prompt_eval_duration"),
                ("eval_ms", "eval_duration"),
            ):
                if data.get(field) is not None:
                    usage[key] = _ms(data.get(field))

            self.last_usage = usage

            return str((data.get("message") or {}).get("content", "")).strip()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500]
            raise ExternalServiceError(
                f"Ollama 返回 {exc.response.status_code}：{detail}"
            ) from exc
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise ExternalServiceError(f"Ollama 调用失败：{exc}") from exc
