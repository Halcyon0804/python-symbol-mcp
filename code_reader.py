"""为 NamiAgent 提供只读的 Python 源码定位工具，使用标准输入输出传递 MCP 消息。"""

import ast
import json
import sys
import tokenize
from pathlib import Path


ROOT = Path.cwd()


def inspect_source(path, name=None):
    file = (ROOT / path).resolve()
    if not file.is_relative_to(ROOT) or file.suffix != ".py":
        raise ValueError("只能读取工作区内的 Python 文件")
    if not file.is_file() or file.stat().st_size > 2_000_000:
        raise ValueError("源文件不存在或超过 2 MB")
    with tokenize.open(file) as source:
        text = source.read()
    tree = ast.parse(text)
    functions = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    functions[f"{node.name}.{method.name}"] = method
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions[node.name] = node
    if name is None:
        return "\n".join(functions) or "没有找到函数或方法"
    if name not in functions:
        raise ValueError("未找到该符号，请用 list_symbols 查看可用名称")
    node = functions[name]
    start = min([node.lineno] + [item.lineno for item in node.decorator_list])
    lines = text.splitlines(keepends=True)
    return f"{path}:{start}-{node.end_lineno}\n" + "".join(lines[start - 1:node.end_lineno])


def schema(name, description, fields):
    return {
        "name": name, "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {key: {"type": "string"} for key in fields},
            "required": fields, "additionalProperties": False,
        },
    }


TOOLS = [
    schema("list_symbols", "列出 Python 文件的顶层函数名和类方法名。", ["path"]),
    schema("read_symbol", "按函数名或类名.方法名读取源码和行号。", ["path", "name"]),
]


def handle(method, params):
    if method == "ping":
        return {}
    if method == "initialize":
        return {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                "serverInfo": {"name": "code-reader", "version": "1.0"}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method != "tools/call":
        raise KeyError(method)
    try:
        args = params.get("arguments", {})
        required = {"path", "name"} if params.get("name") == "read_symbol" else {"path"}
        if not isinstance(args, dict) or set(args) != required or not all(
            isinstance(v, str) and v.strip() for v in args.values()
        ):
            raise ValueError("请按工具定义提供非空字符串参数")
        if params["name"] == "list_symbols":
            text = inspect_source(args["path"])
        elif params["name"] == "read_symbol":
            text = inspect_source(args["path"], args["name"])
        else:
            raise ValueError("未知工具")
    except (OSError, SyntaxError, RuntimeError, UnicodeError):
        return {"content": [{"type": "text", "text": "无法读取或解析 Python 文件"}], "isError": True}
    except (KeyError, TypeError, ValueError) as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    return {"content": [{"type": "text", "text": text}]}


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        raise SystemExit("Usage: python -X utf8 code_reader.py WORKSPACE")
    ROOT = Path(sys.argv[1]).resolve()
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700, "message": "Parse error"}}), flush=True)
            continue
        if not isinstance(request, dict):
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32600, "message": "Invalid request"}}), flush=True)
            continue
        if "id" not in request:
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise TypeError
            reply["result"] = handle(request["method"], params)
        except TypeError:
            reply["error"] = {"code": -32602, "message": "Invalid params"}
        except KeyError:
            reply["error"] = {"code": -32601, "message": "未知方法或参数缺失"}
        print(json.dumps(reply, ensure_ascii=False), flush=True)
