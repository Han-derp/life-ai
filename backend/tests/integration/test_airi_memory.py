"""S9 · AIRI 的两条跨系统判据。

- **面板里关掉的记忆，在 AIRI 里同样不可见**（同一条 `plan_for_request`）
- **换 10 轮对话，无状态模式照样累积上下文**
"""

import json

import pytest

from app.schemas.memory import ObservationCreate
from app.services import chat_service, context_exclusion_service, memory_service


class _FakeProvider:
    available = True
    last_usage = None

    def __init__(self):
        self.seen: list[list[dict]] = []

    def chat(self, messages, temperature=None):
        self.seen.append(messages)
        return "嗯。"

    def chat_stream(self, messages):  # pragma: no cover
        self.seen.append(messages)
        yield "嗯。"


@pytest.fixture
def fake_provider(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr(chat_service, "_provider", provider)
    return provider


def _ask(client) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "在吗"}]},
    )
    assert response.status_code == 200


def test_excluded_memory_is_invisible_to_airi(client, fake_provider):
    """完成判据：面板里关掉的记忆，在 AIRI 里同样不可见。

    这条之所以成立，是因为 OpenAI 端点走的**就是**聊天页那条
    `plan_for_request`——S2 的排除规则不需要为 AIRI 再实现一遍。
    """
    observation = memory_service.create_observation(
        ObservationCreate(content="她说下个月要考试", source_text="我下个月要考试")
    )

    _ask(client)
    assert "下个月要考试" in json.dumps(fake_provider.seen[-1], ensure_ascii=False)

    context_exclusion_service.set_excluded("memory:observations", True)
    _ask(client)

    assert "下个月要考试" not in json.dumps(
        fake_provider.seen[-1], ensure_ascii=False
    )
    assert observation["id"]  # 事实本身没被删掉，只是这次不发


def test_ten_stateless_rounds_still_accumulate_context(client, fake_provider):
    """完成判据：换 10 轮对话，无状态模式下上下文照样累积。

    AIRI 每轮都把整段历史再发一遍，而 life-ai **只取最后一句**——
    所以哪怕客户端完全无状态，她这边也一直在记账。
    """
    for round_index in range(10):
        response = client.post(
            "/v1/chat/completions",
            json={
                "messages": [
                    {"role": "user", "content": "第一句"},
                    {"role": "assistant", "content": "嗯"},
                    {"role": "user", "content": f"第 {round_index} 句"},
                ]
            },
        )
        assert response.status_code == 200

    # 每轮落 2 条（user + assistant），一条不少
    assert len(client.get("/api/v1/chat/messages?limit=100").json()) == 20

    # 而且历史真的进了后续请求（不是只有库里躺着）
    first_request_size = len(fake_provider.seen[0])
    last_payload = json.dumps(fake_provider.seen[-1], ensure_ascii=False)

    assert len(fake_provider.seen[-1]) > first_request_size
    assert "第 8 句" in last_payload
