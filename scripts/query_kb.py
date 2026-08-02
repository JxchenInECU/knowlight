"""知识库查询 CLI —— 支持单次查询和交互模式。

用法：
  # 单次查询
  python scripts/query_kb.py --kb autosar_r25_11 "Com 模块的作用是什么"

  # 指定模型档位
  python scripts/query_kb.py --kb autosar_r25_11 -m pro "解释 PduR 的路由架构"

  # 交互模式（不提供问题）
  python scripts/query_kb.py --kb autosar_r25_11

  # 列出可用知识库
  python scripts/query_kb.py --list
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
    os.environ[_k] = ""
os.environ["no_proxy"] = "*"
os.environ["PYTHONIOENCODING"] = "utf-8"
# PG 环境变量默认值由 knowlight.core.config 模块加载时注入（单一数据源）

from rich.console import Console
from rich.markdown import Markdown

console = Console()


def render_answer(text: str, plain: bool):
    if plain:
        console.print(f"\n{text}\n")
    else:
        console.print()
        console.print(Markdown(text))
        console.print()


def main():
    parser = argparse.ArgumentParser(description="知识库查询")
    parser.add_argument("--kb", help="知识库名（如 autosar_r25_11）")
    parser.add_argument("question", nargs="?", help="问题（不提供则进入交互模式）")
    parser.add_argument("--model", "-m", default="auto",
                        choices=["auto", "flash", "pro"],
                        help="模型档位: auto/flash/pro")
    parser.add_argument("--top-k", "-k", type=int, default=None,
                        help="检索 top-k")
    parser.add_argument("--plain", "-p", action="store_true",
                        help="纯文本输出，禁用 Markdown 渲染")
    parser.add_argument("--list", action="store_true",
                        help="列出所有可用知识库")
    args = parser.parse_args()

    from knowlight.core.config import load_kb_config, list_knowledge_bases_with_status
    from knowlight.profiles import load_profile
    from knowlight.core.engine import Engine

    # --list: 列出知识库（区分可用/未启用）
    if args.list:
        kbs = list_knowledge_bases_with_status()
        available = [k for k in kbs if k["available"]]
        unavailable = [k for k in kbs if not k["available"]]
        console.print(f"\n[bold]可用知识库 ({len(available)}):[/bold]")
        for k in available:
            console.print(f"  • {k['name']}  [dim]profile={k['profile']}, workspace={k['workspace']}[/dim]")
        if unavailable:
            console.print(f"\n[dim]未启用 ({len(unavailable)}) — profile 不可用：[/dim]")
            for k in unavailable:
                console.print(f"  ○ {k['name']}  [red]{k['reason']}[/red]")
        return

    if not args.kb:
        console.print("[red]错误：必须指定 --kb <知识库名>，或用 --list 查看可用知识库[/red]")
        sys.exit(1)

    # 加载引擎
    try:
        kb_config = load_kb_config(args.kb)
        profile = load_profile(kb_config.profile)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        sys.exit(1)
    except KeyError as e:
        console.print(f"[red]Profile 错误: {e}[/red]")
        console.print(f"[dim]知识库 '{args.kb}' 的 config.json 指向 profile '{kb_config.profile}'，"
                      f"但该 profile 未注册。检查 knowlight/profiles/__init__.py 的 REGISTRY。[/dim]")
        sys.exit(1)

    console.print(f"[dim]Loading {profile.display_name} (workspace={kb_config.workspace})...[/dim]")
    engine = Engine(profile, kb_config)
    engine.load_chunk_metadata()

    # 单次查询
    if args.question:
        with console.status("[dim]查询中...[/dim]"):
            resp = engine.query(args.question, model_choice=args.model, top_k=args.top_k)
        console.print(f"\n模型: [bold]{resp['model_used']}[/bold]")
        console.print(f"来源: {', '.join(resp['sources']) if resp['sources'] else '无'}")
        render_answer(resp["answer"], args.plain)
        return

    # 交互模式
    console.print(f"\n[bold]交互模式[/bold] — 知识库: {args.kb}")
    console.print("[dim]输入问题查询，/model [auto|flash|pro] 切换模型，/clear 清历史，exit 退出[/dim]\n")

    model_choice = args.model
    history = []

    while True:
        try:
            q = input(f"[{model_choice}] Question > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not q:
            continue
        if q.lower() in ("exit", "quit"):
            break
        if q.startswith("/model "):
            model_choice = q.split(" ", 1)[1]
            console.print(f"  [dim]模型切换: {model_choice}[/dim]")
            continue
        if q == "/clear":
            history.clear()
            console.print("  [dim]对话历史已清除[/dim]")
            continue
        if q.startswith("/"):
            console.print("  [dim]命令: /model [auto|flash|pro], /clear, exit[/dim]")
            continue

        # 查询（多轮：有历史先改写）
        original_q = q
        if history:
            with console.status("[dim]结合历史重写问题...[/dim]"):
                q = engine.rewrite_query(history, q)
            if q != original_q:
                console.print(f"  [dim]↳ {q}[/dim]")

        with console.status("[dim]查询中...[/dim]"):
            resp = engine.query(q, model_choice=model_choice, top_k=args.top_k)
        history.append({"question": original_q, "answer": resp["answer"]})

        console.print(f"\n模型: [bold]{resp['model_used']}[/bold]")
        console.print(f"来源: {', '.join(resp['sources']) if resp['sources'] else '无'}")
        render_answer(resp["answer"], args.plain)
        console.print("-" * 60)


if __name__ == "__main__":
    main()
