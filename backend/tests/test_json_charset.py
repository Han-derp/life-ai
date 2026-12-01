"""全站的 JSON 响应必须**明确声明 UTF-8**。

JSON 规范（RFC 8259）说默认就是 UTF-8 ✓，所以严格讲不写也对 ——
但老客户端（Windows PowerShell 5.1、某些桌面 app）看到 `application/json`
上没有 charset，就按 Latin-1 解 ✗ → 中文全成乱码。

实测（AIRI 联调）：`Invoke-RestMethod` 打回来的中文是
`ä½ æ¯å¯¹é£ä¸ª…` 这个样子 ✓ —— 那次聊天本身是**成功**的，
但人眼看不出内容，等于白联调 ✓。
"""

import pytest


@pytest.fixture
def fake_chat(monkeypatch):
    """⚠️ 必须换掉 provider —— 否则这条测试会**真的去打 API** ✗。"""
    from app.services import chat_service

    class _Fake:
        name = "deepseek"
        available = True
        last_usage = None

        def chat(self, messages, temperature=None, json_mode=False):
            return "中文回复，用来确认编码"

        def chat_stream(self, messages, temperature=None, json_mode=False):
            yield "中文回复，用来确认编码"

    monkeypatch.setattr(chat_service, "_provider", _Fake())


def test_health_declares_utf8(client):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert "charset=utf-8" in response.headers["content-type"]


def test_the_openai_compat_endpoints_declare_utf8(client, fake_chat):
    """★ 这两个是**第三方客户端**打进来的门面，最容易栽在这里。

    （流式那条走 `StreamingResponse`，content-type 是 `text/event-stream` ✓，
     所以这里只盯非流式 ✓。）
    """
    models = client.get("/v1/models")
    assert "charset=utf-8" in models.headers["content-type"]

    completion = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "在吗"}]},
    )
    assert "charset=utf-8" in completion.headers["content-type"]
