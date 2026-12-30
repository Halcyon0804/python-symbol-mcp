"""默认离线评测。用 --ask "agent.py 中的 run 如何调用工具？" 发起在线问答。"""

import argparse
import ast
import os
import sys
from pathlib import Path

from review import ReviewedTools

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "NamiAgent" / "lessons" / "lesson-11"
if not (SOURCE / "agent.py").is_file():
    raise SystemExit("请先运行 git submodule update --init")
os.environ["NAMI_WORKSPACE"] = str(SOURCE)
sys.path.insert(0, str(SOURCE))
import agent
import mcp_client

LIST = "mcp__code__list_symbols"
READ = "mcp__code__read_symbol"
FIND = "mcp__code__find_symbol"


def session():
    return agent.Session("code-reader", persist=False, tools=[LIST, READ, FIND],
                         system="只读分析代码。未知路径时按名称查找定义，已知路径时列出符号。按需查看实现，引用文件名与行号。")


def benchmark():
    sys.path.insert(0, str(SOURCE / "tests"))
    from fake import FakeClient, tool_call

    total = full_hits = symbol_hits = full_chars = symbol_chars = 0
    files = sorted(SOURCE.glob("*.py"))
    for file in files:
        source = file.read_text(encoding="utf-8")
        # 用 AST 节点的源码区间作为对照，检查函数体是否完整出现在工具返回值中。
        for node in ast.parse(source).body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            expected = ast.get_source_segment(source, node)
            path = {"path": file.name}
            task = f"定位 {file.name} 中的 {node.name}"
            baseline = FakeClient([[tool_call("file", "read_file", path)], "完成"])
            original = agent.Session("file", persist=False, tools=["read_file"], system="读取代码")
            agent.run(original, task, baseline, log=lambda line: None)
            whole = baseline.seen[-1][-1]["content"]
            replay = FakeClient([[tool_call("index", LIST, path)],
                                 [tool_call("body", READ, dict(path, name=node.name))], "完成"])
            agent.run(session(), task, replay, log=lambda line: None)
            outputs = [m for m in replay.seen[-1] if m["role"] == "tool"]
            assert [m["tool_call_id"] for m in outputs] == ["index", "body"]
            index, body = [m["content"] for m in outputs]
            assert node.name in index.splitlines() and body.startswith(file.name + ":")
            total += 1
            full_hits += expected in whole
            symbol_hits += expected in body
            full_chars += len(whole)
            symbol_chars += len(index) + len(body)
    print(f"{len(files)} 个文件，{total} 个顶层函数，离线回放")
    print(f"整文件读取：完整 {full_hits}/{total}，工具返回 {full_chars} 字符")
    print(f"目录和函数：完整 {symbol_hits}/{total}，工具返回 {symbol_chars} 字符")
    print(f"工具返回字符数减少 {1 - symbol_chars / full_chars:.1%}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ask")
    mode.add_argument("--review", action="store_true", help="离线演示逐次授权与审计")
    args = parser.parse_args()
    server = mcp_client.MCPServer("code", sys.executable,
                                  ["-B", "-X", "utf8", str(HERE / "code_reader.py"), str(SOURCE)])
    try:
        server.initialize()
        if args.review or args.ask:
            server = ReviewedTools(server)
        mcp_client.register_server(server, safe={"find_symbol", "list_symbols", "read_symbol"})
        if args.review:
            print(server.call_tool("find_symbol", {"name": "Session.save"}))
            print(server.call_tool("read_symbol", {"path": "agent.py", "name": "Session.save"}))
        elif args.ask:
            if not os.getenv("API_KEY"):
                parser.error("在线问答需配置 API_KEY，可通过 BASE_URL 和 MODEL 指定服务。")
            print("模型服务商将收到你的问题、符号信息及经你逐次允许的源码。")
            with agent.make_client() as client:
                print(agent.run(session(), args.ask, client, log=lambda _: None))
        else:
            benchmark()
            assert "agent.py:" in server.call_tool("find_symbol", {"name":"Session.save"})
            method = server.call_tool("read_symbol", {"path": "agent.py", "name": "Session.save"})
            assert "def save(" in method
            for path, name in [("agent.py", "missing"), ("../agent.py", "run"), ("readme.md", "run")]:
                assert server.call_tool("read_symbol", {"path": path, "name": name}).startswith("Error:")
            print("类方法、缺失符号、越界路径和非 Python 文件检查通过")
    finally:
        server.close()


if __name__ == "__main__":
    main()
