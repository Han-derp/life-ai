"""本地模型对照实验：用真实的 system prompt 测试 Ollama。

这不是产品代码，是一次性的验证工具（可随时删除）。

为什么需要它：
    在 Ollama 命令行里用 `/set system` 测试**结论不可靠**——
    该命令是**追加**到系统提示词，而不是替换（ollama/ollama#2568），
    而且命令行对 system message 的支持本身就有已知问题（ollama/ollama#4383）。
    本脚本直接调用 HTTP API，和产品实际请求方式一致。

用法（在 backend/ 目录下）：
    python -m scripts.try_local_model
    python -m scripts.try_local_model --model qwen2.5:3b
    python -m scripts.try_local_model --base-url http://127.0.0.1:11434

前提：
    ollama serve 正在运行（Ollama 桌面版默认已运行）。
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROMPTS_DIR = BACKEND_DIR / "app" / "prompts"
PERSONAS_DIR = BACKEND_DIR / "personas"

# 三个测试场景，覆盖"短回复 / 中长回复 / 情感场景"
TEST_TURNS = [
    "我喜欢你。",
    "今天背了两小时单词，有点累，不想动。",
    "你觉得我这个人怎么样？说实话。",
]

# 保守起点：核显没有独立显存，num_ctx 开太大会挤占系统内存
NUM_CTX = 4096
NUM_PREDICT = 400


def load_system_prompt() -> str:
    """和产品一致的来源：**当前人格文件 + 通用骨架**。

    S3 起人格不再是 app/prompts/persona_core.md，
    而是 personas/<当前人格>/persona.md（见 personas/README.md）。
    """
    try:
        from app.core.persona_loader import load_persona_text
        from app.services.persona_service import active_persona_name

        persona_name = active_persona_name()
        persona = load_persona_text(persona_name)
        print(f"  人格      : {persona_name}")
    except Exception as exc:  # 数据库还没初始化时退回 .env 默认
        from app.core.config import PERSONA

        persona_name = PERSONA
        persona = (PERSONAS_DIR / persona_name / "persona.md").read_text(
            encoding="utf-8"
        ).strip()
        print(f"  人格      : {persona_name}（回退：{exc}）")

    rules_path = PROMPTS_DIR / "behavior_rules.md"
    if rules_path.exists():
        return f"{persona}\n\n{rules_path.read_text(encoding='utf-8').strip()}"

    print(f"  ⚠️ 找不到 {rules_path}，已跳过")
    return persona


def call_ollama(base_url: str, model: str, messages: list[dict], num_ctx: int, num_predict: int) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        # Ollama 默认 num_ctx 只有 2048，必须显式放大，否则长上下文会被静默截断
        "options": {"num_ctx": num_ctx, "num_predict": num_predict},
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="本地模型对照实验")
    parser.add_argument("--model", default="qwen2.5:3b", help="Ollama 模型名")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434", help="Ollama 地址")
    parser.add_argument("--num-ctx", type=int, default=NUM_CTX, help="上下文长度")
    parser.add_argument("--num-predict", type=int, default=NUM_PREDICT, help="最多生成多少 token")
    args = parser.parse_args()

    print("=" * 72)
    print("本地模型对照实验（真实 system prompt）")
    print("=" * 72)
    print(f"模型      : {args.model}")
    print(f"地址      : {args.base_url}")
    print(f"num_ctx   : {args.num_ctx}")

    system_prompt = load_system_prompt()
    print(f"人格长度  : {len(system_prompt)} 字符（persona.md + behavior_rules.md）")
    print("-" * 72)
    print("【本次发送的 system prompt】")
    print(system_prompt)
    print("-" * 72)

    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    totals: list[dict] = []

    for index, user_text in enumerate(TEST_TURNS, start=1):
        messages.append({"role": "user", "content": user_text})
        print(f"\n【第 {index} 轮】你：{user_text}")
        print("她：", end="", flush=True)

        started = time.perf_counter()
        try:
            data = call_ollama(
                args.base_url, args.model, messages, args.num_ctx, args.num_predict
            )
        except urllib.error.URLError as exc:
            print(f"\n❌ 连接 Ollama 失败：{exc}")
            print("   请确认 Ollama 正在运行（Ollama 桌面版默认已运行）。")
            return
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            print(f"\n❌ Ollama 返回 {exc.code}：{body}")
            print(f"   如果提示模型不存在，先执行：ollama pull {args.model}")
            return
        elapsed = time.perf_counter() - started

        reply = (data.get("message") or {}).get("content", "").strip()
        print(reply)

        eval_count = data.get("eval_count") or 0
        eval_duration_ns = data.get("eval_duration") or 0
        load_duration_ns = data.get("load_duration") or 0
        speed = eval_count / (eval_duration_ns / 1e9) if eval_duration_ns else 0.0

        totals.append({"elapsed": elapsed, "speed": speed, "tokens": eval_count})
        print(
            f"   ⏱  总耗时 {elapsed:.1f}s"
            f"  |  生成 {eval_count} token"
            f"  |  速度 {speed:.1f} tok/s"
            f"  |  模型加载 {load_duration_ns / 1e9:.1f}s"
        )
        messages.append({"role": "assistant", "content": reply})

    if totals:
        speeds = [item["speed"] for item in totals if item["speed"]]
        elapsed_list = [item["elapsed"] for item in totals]
        print("\n" + "=" * 72)
        print("【汇总】")
        if speeds:
            print(f"平均生成速度   : {sum(speeds) / len(speeds):.1f} tok/s")
            print(f"最慢一轮生成   : {min(speeds):.1f} tok/s")
        print(f"最慢一轮总耗时 : {max(elapsed_list):.1f}s")
        print("-" * 72)
        print("【判断标准】")
        print("  速度       > 15 tok/s  → 聊天流畅")
        print("            10–15 tok/s  → 能用，长回复会等")
        print("            < 10 tok/s   → 聊天体验很差")
        print("  质量       她有没有说'我是通义千问' / '我没有情感' / '作为AI助手'？")
        print("             出现了 = 人格没盖住基座，换纯文本模型再试")
        print("  对比       把同样的三轮问题发给 DeepSeek，比语气和长度")
        print("=" * 72)


if __name__ == "__main__":
    main()
