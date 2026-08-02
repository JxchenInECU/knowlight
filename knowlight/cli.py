"""knowlight 统一 CLI 入口。

子命令：
  knowlight build   --kb <name> [--full] [--parallel N]   构建/增量构建知识库
  knowlight query   --kb <name> "问题"                     查询知识库
  knowlight serve   [--kb <default>] [--port 8000]        启动 API 服务
  knowlight list                                           列出可用知识库

也可直接用 scripts/ 下的独立脚本。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# 禁用代理
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
    os.environ[_k] = ""
os.environ.setdefault("no_proxy", "*")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def cmd_build(args):
    """构建知识库。委托给 scripts/build_kb.py（subprocess，保留完整功能）。"""
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    build_script = scripts_dir / "build_kb.py"
    if not build_script.exists():
        print(f"构建脚本不存在: {build_script}")
        sys.exit(1)

    import subprocess
    cmd = [sys.executable, str(build_script), "--kb", args.kb, "--parallel", str(args.parallel)]
    if args.full:
        cmd.append("--full")
    print(f"启动构建: {' '.join(cmd)}\n")
    subprocess.run(cmd)


def cmd_query(args):
    """查询知识库。"""
    from knowlight.core.config import load_kb_config
    from knowlight.profiles import load_profile
    from knowlight.core.engine import Engine

    kb_config = load_kb_config(args.kb)
    profile = load_profile(kb_config.profile)

    engine = Engine(profile, kb_config)
    engine.load_chunk_metadata()

    if args.question:
        resp = engine.query(args.question, model_choice=args.model)
        print(f"\n模型: {resp['model_used']}")
        print(f"来源: {', '.join(resp['sources']) if resp['sources'] else '无'}")
        print(f"\n{resp['answer']}\n")
    else:
        print(f"未提供问题。交互模式请用: python scripts/query_kb.py --kb {args.kb}")


def cmd_serve(args):
    """启动 API 服务。"""
    if args.kb:
        os.environ["DEFAULT_KB"] = args.kb
    from knowlight.api.server import run
    print(f"启动 knowlight API (port={args.port})")
    if args.kb:
        print(f"默认预加载知识库: {args.kb}")
    run(port=args.port)


def cmd_list(args):
    """列出可用知识库。"""
    from knowlight.core.config import list_knowledge_bases_with_status
    from knowlight.profiles import REGISTRY

    kbs = list_knowledge_bases_with_status()
    available = [k for k in kbs if k["available"]]
    unavailable = [k for k in kbs if not k["available"]]

    print(f"\n可用知识库 ({len(available)}):")
    for k in available:
        print(f"  • {k['name']}  [profile={k['profile']}, workspace={k['workspace']}]")
    if unavailable:
        print(f"\n未启用知识库 ({len(unavailable)}) — config.json 存在但 profile 不可用：")
        for k in unavailable:
            print(f"  ○ {k['name']}  [{k['reason']}]")

    print(f"\n已注册 Profiles ({len(REGISTRY)}):")
    for name in REGISTRY:
        print(f"  • {name}")


def main():
    parser = argparse.ArgumentParser(
        prog="knowlight",
        description="领域可插拔的 GraphRAG 知识库系统",
    )
    sub = parser.add_subparsers(dest="command", help="子命令")

    # build
    p_build = sub.add_parser("build", help="构建知识库")
    p_build.add_argument("--kb", required=True, help="知识库名")
    p_build.add_argument("--full", action="store_true", help="全量重建")
    p_build.add_argument("--parallel", type=int, default=8, help="并行度")
    p_build.set_defaults(func=cmd_build)

    # query
    p_query = sub.add_parser("query", help="查询知识库")
    p_query.add_argument("--kb", required=True, help="知识库名")
    p_query.add_argument("question", nargs="?", help="问题")
    p_query.add_argument("-m", "--model", default="auto", choices=["auto", "flash", "pro"])
    p_query.set_defaults(func=cmd_query)

    # serve
    p_serve = sub.add_parser("serve", help="启动 API 服务")
    p_serve.add_argument("--kb", help="默认预加载的知识库")
    p_serve.add_argument("--port", type=int, default=8000, help="端口")
    p_serve.set_defaults(func=cmd_serve)

    # list
    p_list = sub.add_parser("list", help="列出可用知识库")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    args.func(args)


if __name__ == "__main__":
    main()
