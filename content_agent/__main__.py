"""Command line and local web entry point."""

import argparse
import json
from pathlib import Path
import sys

from .agent import ContentAgent
from .models import InputError


def main():
    parser = argparse.ArgumentParser(prog="python -m content_agent", description="直播内容指令 Agent")
    parser.add_argument("--strategy", type=Path, help="覆盖部分默认配置的策略 JSON 文件")
    subs = parser.add_subparsers(dest="command", required=True)
    cli = subs.add_parser("decide", help="对一份直播快照生成指令")
    cli.add_argument("input", help="JSON 文件路径，或用 - 从标准输入读取")
    serve = subs.add_parser("serve", help="启动本地 Web 演示与 HTTP API")
    serve.add_argument("--host", default="127.0.0.1", help="默认仅监听本机")
    serve.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    try:
        agent = ContentAgent.configured(args.strategy)
        if args.command == "serve":
            from .server import run
            run(agent, args.host, args.port)
        else:
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
            result = agent.decide(json.loads(raw))
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (InputError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
