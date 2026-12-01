"""OpenAI 兼容端点（DEVELOPMENT_PLAN v2.0 · S9）—— 给 AIRI 桌宠用。

AIRI 只会说 OpenAI 的方言，所以这里做一层翻译；但**内部走的还是同一套东西**：
S1 的块组装 + S2 的排除规则 + 同一个人格 + 同一份记忆。

三个刻意的决定：

1. **忽略 AIRI 传来的历史。** 它只允许贡献"这次说了什么"这一句。
   人格、记忆、上下文全部由 life-ai 提供——因为方案要求 AIRI 侧
   **禁用角色卡、禁用人格、禁用记忆**。它传的历史如果被采纳，
   等于绕过 S1/S2：她会一边记得你，一边从别处捡回一套设定。
2. **`model` 字段只做回显**，不参与选择模型。模型由 `.env` 决定。
3. **非流式和流式都支持。** 流式直接消费 `chat_service.stream_chat()` 的事件
   再翻成 OpenAI 的分块格式，所以落库、失败标记、部分回复的持久化
   这些行为两边完全一致——不需要把 S6 的逻辑抄第二遍。
"""

import json
import time
from typing import Any, Iterator
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.exceptions import DomainValidationError
from app.services import chat_service

router = APIRouter(tags=["openai-compat"])

DEFAULT_MODEL_NAME = "life-ai"


class OpenAIChatMessage(BaseModel):
    role: str = "user"
    content: Any = None


class OpenAIChatRequest(BaseModel):
    model: str = DEFAULT_MODEL_NAME
    messages: list[OpenAIChatMessage] = Field(default_factory=list)
    stream: bool = False
    # OpenAI 客户端还会带 temperature / top_p / stream_options 之类。
    # **一律忽略**：这些由 life-ai 自己决定，不该被桌宠覆盖。
    model_config = {"extra": "ignore"}


def _text_of(message: OpenAIChatMessage) -> str:
    """取出消息文本，兼容 content 是字符串或 ``[{type: text}]`` 两种写法。"""
    raw = message.content
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts = []
        for part in raw:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
        return "\n".join(parts)
    return ""


def _latest_user_content(messages: list[OpenAIChatMessage]) -> str:
    for message in reversed(messages):
        if message.role == "user":
            text = _text_of(message).strip()
            if text:
                return text
    return ""


def _completion_id() -> str:
    return f"chatcmpl-{uuid4().hex[:24]}"


def _usage_of() -> dict:
    usage = chat_service.last_usage() or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _chunk(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chunk_payload(completion_id: str, created: int, model: str, delta: dict, finish=None) -> dict:
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _stream(content: str, model: str) -> Iterator[str]:
    created = int(time.time())
    completion_id = _completion_id()

    for line in chat_service.stream_chat(content):
        if not line.startswith("data: "):
            continue
        try:
            event = json.loads(line[len("data: ") :].strip())
        except json.JSONDecodeError:
            continue

        kind = event.get("type")
        if kind == "delta" and event.get("text"):
            yield _chunk(
                _chunk_payload(completion_id, created, model, {"content": event["text"]})
            )
        elif kind in ("done", "error"):
            # error 不往外抛：S6 已经把部分回复落库了。
            # 这里按 OpenAI 的格式正常收尾，AIRI 才不会一直等下去。
            yield _chunk(_chunk_payload(completion_id, created, model, {}, finish="stop"))

    yield "data: [DONE]\n\n"


@router.post("/v1/chat/completions")
def chat_completions(payload: OpenAIChatRequest):
    """OpenAI 兼容的对话端点。

    AIRI 侧配成 OpenAI 兼容 provider，base_url 指向 life-ai 即可；
    **角色卡、人格、记忆都要在 AIRI 侧关掉**，否则会出现两套设定。
    """
    content = _latest_user_content(payload.messages)
    if not content:
        raise DomainValidationError("messages 里没有可用的 user 内容。")

    if payload.stream:
        return StreamingResponse(
            _stream(content, payload.model),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    result = chat_service.send_chat(content)
    return {
        "id": _completion_id(),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": payload.model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": result["assistant_message"]["content"],
                },
                "finish_reason": "stop",
            }
        ],
        "usage": _usage_of(),
    }


@router.get("/v1/models")
def list_models():
    """有些 OpenAI 客户端启动时会先问一句"有哪些模型"。"""
    return {
        "object": "list",
        "data": [
            {
                "id": DEFAULT_MODEL_NAME,
                "object": "model",
                "created": 0,
                "owned_by": "life-ai",
            }
        ],
    }
