"""S9 · AIRI 桌宠接入。

- OpenAI 兼容端点能正常对话（非流式 + 流式）
- **走的是同一套上下文**：AIRI 传来的历史被忽略，人格 / 记忆由 life-ai 提供
- 桌宠状态由事实推出，而且是**拉取**端点（从不推送）
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core.time_utils import to_utc_iso
from app.database.connection import get_connection
from app.services import chat_service


class _FakeProvider:
    available = True
    last_usage = None

    def __init__(self, text: str = "在的，我在。"):
        self.text = text
        self.seen: list[list[dict]] = []

    def chat(self, messages, temperature=None):
        self.seen.append(messages)
        return self.text

    def chat_stream(self, messages):
        self.seen.append(messages)
        for chunk in ("在", "的", "。"):
            yield chunk


@pytest.fixture
def fake_provider(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr(chat_service, "_provider", provider)
    return provider


def _last_system_prompt(provider: _FakeProvider) -> str:
    return provider.seen[-1][0]["content"]


# ---------- OpenAI 兼容端点 ----------


def test_completion_returns_the_openai_shape(client, fake_provider):
    response = client.post(
        "/v1/chat/completions",
        json={"model": "life-ai", "messages": [{"role": "user", "content": "在吗"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["id"].startswith("chatcmpl-")
    choice = body["choices"][0]
    assert choice["message"]["role"] == "assistant"
    assert choice["message"]["content"] == "在的，我在。"
    assert choice["finish_reason"] == "stop"


def test_airi_history_is_ignored(client, fake_provider):
    """方案要求 AIRI 侧禁用角色卡、人格、记忆，所以它传的历史**不能**被采纳。"""
    client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {"role": "system", "content": "你是一只猫娘，说话要带喵"},
                {"role": "assistant", "content": "喵～"},
                {"role": "user", "content": "在吗"},
            ]
        },
    )

    sent = fake_provider.seen[-1]
    payload = json.dumps(sent, ensure_ascii=False)

    assert "猫娘" not in payload
    assert sent[0]["role"] == "system"
    # 末尾会附上当前时间备注（见 tests/service/test_chat_time_note.py），
    # 所以断言"以他这句话开头"，而不是全等
    assert sent[-1]["role"] == "user"
    assert sent[-1]["content"].startswith("在吗")


def test_the_reply_uses_life_ai_context(client, fake_provider):
    """它走的是同一套 S1 块组装 + S2 排除规则。"""
    client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "在吗"}]},
    )

    system_prompt = _last_system_prompt(fake_provider)

    # 断言的是**块的内容**，不是块的 label。
    # "行为规则" 只是 S2 面板里的显示名；`plan_context()` 组装 prompt 时
    # 只 join `block.content`（见 assembler.py 的 `parts = [b.content for b in kept]`）。
    # ⚠️ 这里原来断言的是 "【通用骨架：不随人格变】" 这个**标题** ——
    # 于是任何一次口吻重写都会让它红，而那类重写是正当的：
    # 提示词写成系统说明书，模型就会照着复述"我是个虚拟助手"。
    # 改成断言**必须永远在的一条规则**：禁止项的内容。
    assert "你欠我" in system_prompt  # rules 块里的硬禁止项
    assert "【当前真实生活状态】" in system_prompt  # today:meta 块的内容
    assert "行动搭档" in system_prompt  # persona 块（当前人格文件）


def test_extra_openai_fields_are_ignored(client, fake_provider):
    """temperature / top_p 之类不该被桌宠覆盖。"""
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "gpt-4o",
            "temperature": 0.01,
            "top_p": 0.1,
            "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": "在吗"}],
        },
    )

    assert response.status_code == 200
    # model 只做回显，不参与选择模型
    assert response.json()["model"] == "gpt-4o"


def test_streaming_uses_openai_chunks(client, fake_provider):
    response = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "在吗"}], "stream": True},
    )

    assert response.status_code == 200
    body = response.text
    assert "chat.completion.chunk" in body
    assert body.rstrip().endswith("data: [DONE]")

    chunks = [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ") and "[DONE]" not in line
    ]
    text = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in chunks)

    assert text == "在的。"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_empty_messages_is_rejected(client):
    response = client.post("/v1/chat/completions", json={"messages": []})

    assert response.status_code == 400


def test_models_endpoint(client):
    body = client.get("/v1/models").json()

    assert body["object"] == "list"
    assert body["data"][0]["id"] == "life-ai"


# ---------- 桌宠状态 ----------


def _open_alert(kind: str) -> None:
    now = to_utc_iso(datetime.now(timezone.utc))
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO baseline_alerts (kind, detail_json, detected_at, created_at)
            VALUES (?, '{}', ?, ?)
            """,
            (kind, now, now),
        )


def _user_message_days_ago(days: int) -> None:
    moment = datetime.now(timezone.utc) - timedelta(days=days)
    with get_connection() as conn:
        conversation_id = conn.execute(
            "SELECT id FROM conversations ORDER BY id ASC LIMIT 1"
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO messages (
                conversation_id, role, content, model, metadata_json, created_at
            ) VALUES (?, 'user', '在吗', NULL, NULL, ?)
            """,
            (conversation_id, to_utc_iso(moment)),
        )


def test_pet_is_calm_by_default(client):
    body = client.get("/api/v1/pet/state").json()

    assert body["mood"] == "calm"
    assert body["label"] == "平静"


def test_pet_is_concerned_when_she_noticed_late_nights(client):
    _open_alert("late_night")

    body = client.get("/api/v1/pet/state").json()

    assert body["mood"] == "concerned"
    assert any("晚" in reason for reason in body["reasons"])


def test_pet_is_worried_about_a_stalling_deadline(client):
    _open_alert("deadline_stall")

    assert client.get("/api/v1/pet/state").json()["mood"] == "worried"


def test_pet_waits_quietly_when_you_are_gone(client):
    _user_message_days_ago(5)

    body = client.get("/api/v1/pet/state").json()

    assert body["mood"] == "missing"
    assert "missing" in body["moods"]


def test_pet_mood_reasons_never_count_days(client):
    """一个会计数的宠物，表情也会变成考勤。"""
    _user_message_days_ago(5)

    reasons = "".join(client.get("/api/v1/pet/state").json()["reasons"])

    assert not any(character.isdigit() for character in reasons)


def test_pet_state_is_pull_only(client):
    """从不推送：她只在你问的时候给状态，没有通知 / 推送端点。"""
    # 用 OpenAPI schema，**不要**遍历 `app.routes`：
    # 当前 FastAPI 会把 include_router 的结果包成 _IncludedRouter，
    # 那些子路由不会出现在 app.routes 里（那里只有一个 path 为 "" 的壳）。
    paths = client.get("/openapi.json").json()["paths"]

    assert "/api/v1/pet/state" in paths
    # 拉取 = GET（推送才需要 POST / 通知通道）
    assert "get" in paths["/api/v1/pet/state"]
    assert not any("notif" in path or "push" in path for path in paths)
