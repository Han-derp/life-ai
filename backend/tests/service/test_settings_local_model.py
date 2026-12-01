"""换本地模型时必须**只能挑本机装好的**。

同一类坑发生过一次了：用户填 `deepseek-chat`（已停用），
得到的只有"模型不存在"，完全看不出问题在哪。
所以这里拦截得早一点，并且**把可选项列出来**。

⚠️ 这个文件**只测拒绝路径**。接受路径会真的写 `backend/.env`，
在测试里做那件事是不可接受的 —— 那是用户的真实配置。
"""

import pytest

from app.core.exceptions import DomainValidationError
from app.services import settings_service


def test_an_uninstalled_local_model_is_rejected(client, monkeypatch):
    monkeypatch.setattr(
        settings_service, "installed_ollama_models", lambda: ["qwen2.5:3b"]
    )

    with pytest.raises(DomainValidationError) as error:
        settings_service.save(ollama_model="qwen2.5:7b")

    message = str(error.value)
    # 说清两件事：本机有什么、以及该跑什么命令
    assert "qwen2.5:3b" in message
    assert "ollama pull qwen2.5:7b" in message


def test_an_installed_local_model_passes_validation(client, monkeypatch):
    """装好了就让它过校验。

    ⚠️ 断言的是**写进 `.env` 的值**，不是当前进程的配置 ——
    第一版我断言了 `status()["ollama"]["model"]`，
    但那个读的是 `config.OLLAMA_MODEL`，而我把 `_apply_runtime` 也 mock 掉了，
    它当然不会变 ✗。断言"写了什么"才对。
    """
    written: dict = {}
    monkeypatch.setattr(
        settings_service, "installed_ollama_models", lambda: ["qwen2.5:7b"]
    )
    monkeypatch.setattr(
        settings_service,
        "update_env_file",
        lambda updates: written.update(updates),
    )
    monkeypatch.setattr(settings_service, "_apply_runtime", lambda updates: None)

    settings_service.save(ollama_model="qwen2.5:7b")

    assert written["OLLAMA_MODEL"] == "qwen2.5:7b"


def test_a_broken_ollama_lookup_does_not_block_saving(client, monkeypatch):
    """读不到本机模型列表时（Ollama 没运行）**不要**因此拒绝保存 ——
    那会把"Ollama 没起"和"模型名写错"混成一件事 ✗。"""
    monkeypatch.setattr(settings_service, "installed_ollama_models", lambda: [])
    monkeypatch.setattr(settings_service, "update_env_file", lambda updates: None)
    monkeypatch.setattr(settings_service, "_apply_runtime", lambda updates: None)

    assert settings_service.save(ollama_model="qwen2.5:7b")
