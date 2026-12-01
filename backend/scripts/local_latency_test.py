"""长上下文 / 首字延迟测试（独立工具，可随时删除）。

为什么单独一个文件：
    scripts/try_local_model.py 是"短提示词下的速度和人格测试"，
    它测不出真实生产环境的问题——**上下文一长，首字延迟会爆炸**。

本脚本回答一个具体问题：
    当上下文达到生产量级（约 6000 token）时，她开口之前你要等多久？

为什么首字延迟比总耗时重要：
    短提示词下模型跑得动（3b 实测 18 tok/s），但生产环境的 system prompt 含
    persona + behavior_rules + 长期记忆 + Today Context + 最近聊天。
    提示词处理是**线性**的：上下文翻 9 倍，等待就翻 9 倍。
    而聊天场景里，屏幕上什么都不动的这段时间最致命。

用法（在 backend/ 目录下）：
    python -m scripts.local_latency_test --model qwen2.5:3b
    python -m scripts.local_latency_test --model qwen2.5:3b --target-tokens 8000
    python -m scripts.local_latency_test --model qwen2.5:3b --baseline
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

# 真实 Today Context 的形状。内容语义不影响处理时间（只与 token 数有关），
# 但形状接近真实能让"这段上下文有多大"更直观。
FILLER = """【当前真实生活状态】
当地日期：2026-10-12（Asia/Shanghai）

【今日日程】
- #41 高等数学复习 | 09:00 ~ 10:30 | pending / upcoming
- #42 英语听力练习 | 14:00 ~ 15:00 | pending / upcoming

【DDL：逾期 + 未来7天】
- #108 交实验报告 | 截止 2026-10-13T23:59 | 即将到期 | priority=2
- #109 背完第 5 单元单词 | 截止 2026-10-14T23:59 | upcoming | priority=1
- #110 复习期中考试范围 | 截止 2026-10-18T23:59 | upcoming | priority=2

【今日习惯】
- 背单词：120 页 | 达标=True
- 喝水：1500 ml | 达标=False
- 睡前不看手机：未记录 | 达标=False

【番茄】完成 3 个，共 75 分钟
- 交实验报告：2 个 / 50 分钟
- 高等数学复习：1 个 / 25 分钟

【实际时间轴】
- 08:40 起床 / 09:05 高等数学复习 / 10:40 背单词 / 13:20 午饭
- 14:00 英语听力练习 / 16:30 整理笔记 / 19:00 写实验报告 / 21:30 休息

【她记得的事（长期记忆）】
- 你讨厌被叫"小朋友"
- 你在考试周容易晚睡，而且越晚越焦虑
- 你说过"背单词最痛苦的是开始那五分钟"
- 10/05 你说要开始写实验报告，10/09 还没动，10/10 才写完
- 你觉得"努力"这件事不该拿来比较
- 她答应过你：23:00 之后不主动找你

【最近聊天】
- 你：今天状态一般，感觉什么都没做成
- 她：三项番茄、一次完整的数学复习，这叫没做成？
- 你：可是实验报告还是没动
- 她：那就先动五分钟。你不是自己说过，最难受的是开始那五分钟。
- 你：……有道理
- 她：去吧。写完回来跟我说。

"""

TEST_QUESTION = "你觉得我这个人怎么样？说实话。"


def load_system_prompt() -> tuple[str, str]:
    """和产品一致的来源：当前人格文件 + 通用骨架。"""
    persona_name = "(未知)"
    persona = ""

    try:
        from app.core.persona_loader import load_persona_text
        from app.services.persona_service import active_persona_name

        persona_name = active_persona_name()
        persona = load_persona_text(persona_name)
    except Exception as exc:  # 数据库还没初始化时退回 .env 默认
        from app.core.config import PERSONA

        persona_name = PERSONA
        path = PERSONAS_DIR / persona_name / "persona.md"
        if path.exists():
            persona = path.read_text(encoding="utf-8").strip()
        print(f"  （回退到 {path}：{exc}）")

    rules_path = PROMPTS_DIR / "behavior_rules.md"
    rules = rules_path.read_text(encoding="utf-8").strip() if rules_path.exists() else ""
    return persona_name, f"{persona}\n\n{rules}".strip()


def pad_to_tokens(system_prompt: str, target: int) -> str:
    """把上下文撑到接近 target token（中文约 1 字符 ≈ 1 token）。"""
    current = len(system_prompt)
    if current >= target:
        return system_prompt
    repeats = max(1, (target - current) // len(FILLER))
    blocks = [FILLER for _ in range(repeats)]
    return system_prompt + "\n" + "\n".join(blocks)


def call_ollama(base_url: str, model: str, messages: list[dict], num_ctx: int) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"num_ctx": num_ctx, "num_predict": 300},
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=1800) as response:
        return json.loads(response.read().decode("utf-8"))


def load_deepseek_config() -> tuple[str, str, str] | None:
    env_path = BACKEND_DIR / ".env"
    if not env_path.exists():
        return None
    config: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        config[key.strip()] = value.strip()
    api_key = config.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        return None
    return (
        api_key,
        config.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
        config.get("DEEPSEEK_MODEL", "deepseek-flash"),
    )


def call_deepseek(api_key: str, base_url: str, model: str, messages: list[dict]) -> tuple[str, float]:
    payload = {"model": model, "messages": messages, "temperature": 1.0, "stream": False}
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=300) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"].strip(), time.perf_counter() - started


def main() -> None:
    parser = argparse.ArgumentParser(description="长上下文 / 首字延迟测试")
    parser.add_argument("--model", default="qwen2.5:3b")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--target-tokens", type=int, default=6000)
    parser.add_argument("--question", default=TEST_QUESTION)
    parser.add_argument("--baseline", action="store_true", help="同一上下文发给 DeepSeek 对比")
    args = parser.parse_args()

    print("=" * 72)
    print("长上下文 / 首字延迟测试")
    print("=" * 72)

    persona_name, system_prompt = load_system_prompt()
    padded = pad_to_tokens(system_prompt, args.target_tokens)

    print(f"人格            : {persona_name}")
    print(f"纯提示词长度    : {len(system_prompt)} 字符")
    print(f"★ 撑开的上下文  : {len(padded)} 字符（约 {len(padded)} token）")
    print(f"模型            : {args.model}")
    print(f"num_ctx         : {args.num_ctx}")
    print("-" * 72)
    print(f"问题：{args.question}")
    print("-" * 72)

    messages = [
        {"role": "system", "content": padded},
        {"role": "user", "content": args.question},
    ]

    try:
        started = time.perf_counter()
        data = call_ollama(args.base_url, args.model, messages, args.num_ctx)
        wall = time.perf_counter() - started
    except urllib.error.URLError as exc:
        print(f"❌ 连接 Ollama 失败：{exc}")
        return
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"❌ Ollama 返回 {exc.code}：{body}")
        return

    reply = (data.get("message") or {}).get("content", "").strip()
    print(f"她：{reply}\n")

    load_s = (data.get("load_duration") or 0) / 1e9
    prompt_count = data.get("prompt_eval_count") or 0
    prompt_s = (data.get("prompt_eval_duration") or 0) / 1e9
    eval_count = data.get("eval_count") or 0
    eval_s = (data.get("eval_duration") or 0) / 1e9

    print("【耗时拆解】")
    print(f"  模型加载      : {load_s:.1f}s")
    print(
        f"  提示词处理    : {prompt_s:.1f}s"
        f"（{prompt_count} token，{prompt_count / prompt_s if prompt_s else 0:.0f} tok/s）"
    )
    print(f"  生成回复      : {eval_s:.1f}s（{eval_count} token，{eval_count / eval_s if eval_s else 0:.1f} tok/s）")
    print(f"  端到端总耗时  : {wall:.1f}s")

    first_token = load_s + prompt_s
    print()
    print("=" * 72)
    print(f"★ 首字延迟约 {first_token:.1f}s  ← 用户从发消息到看见第一个字要等这么久")
    print("-" * 72)
    if first_token < 3:
        verdict = "✅ 体感正常"
    elif first_token < 8:
        verdict = "⚠️ 偏慢但能忍"
    else:
        verdict = "❌ 聊天不成立（与她回复长短无关）"
    print(f"  判定：{verdict}")
    print("=" * 72)

    if args.baseline:
        config = load_deepseek_config()
        if config is None:
            print("\n⚠️ 跳过 DeepSeek 对比：.env 里没有 DEEPSEEK_API_KEY")
            return
        api_key, base_url, model = config
        print(f"\n【DeepSeek 对比】同一份上下文，模型 {model}")
        print("-" * 72)
        try:
            ds_reply, ds_elapsed = call_deepseek(api_key, base_url, model, messages)
        except Exception as exc:  # noqa: BLE001 - 一次性工具
            print(f"❌ DeepSeek 调用失败：{exc}")
            return
        print(f"她：{ds_reply}\n")
        print(f"  端到端总耗时  : {ds_elapsed:.1f}s（含网络往返，首字延迟通常远低于此）")


if __name__ == "__main__":
    main()
