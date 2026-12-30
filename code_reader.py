"""为 NamiAgent 提供只读的 Python 源码定位工具，使用标准输入输出传递 MCP 消息。"""

import ast
import json
import os
import sys
import tokenize
from pathlib import Path
from changes import changes, summary


ROOT = Path.cwd()


def parse_source(path):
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
    return text, functions


def inspect_source(path, name=None):
    text, functions = parse_source(path)
    if name is None:
        return "\n".join(functions) or "没有找到函数或方法"
    if name not in functions:
        raise ValueError("未找到该符号，请用 list_symbols 查看可用名称")
    node = functions[name]
    start = min([node.lineno] + [item.lineno for item in node.decorator_list])
    lines = text.splitlines(keepends=True)
    return f"{path}:{start}-{node.end_lineno}\n" + "".join(lines[start - 1:node.end_lineno])


def find_symbol(name, file_limit=300, result_limit=20):
    """Search exact function names or Class.method, without importing any files."""
    skipped = scanned = 0
    matches = []
    ignored = {"venv", "node_modules", "__pycache__", "dist", "build", "site-packages"}
    if not all(part.isidentifier() for part in name.split(".")) or name.count(".") > 1:
        raise ValueError("请提供函数名或类名.方法名")
    for folder, dirs, files in os.walk(ROOT, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ignored
                         and not (Path(folder) / d).is_symlink()
                         and (Path(folder) / d).resolve().is_relative_to(ROOT))
        for filename in sorted(files):
            if not filename.endswith(".py") or filename.startswith("."):
                continue
            file = Path(folder) / filename
            if file.is_symlink():
                continue
            if scanned >= file_limit:
                return "\n".join(matches + [f"已达到 {file_limit} 个文件的检索上限，结果可能不完整"])
            scanned += 1
            path = file.relative_to(ROOT).as_posix()
            try:
                _, symbols = parse_source(path)
            except (OSError, SyntaxError, ValueError, RuntimeError):
                skipped += 1
                continue
            for key, node in symbols.items():
                if key == name or key.split(".")[-1] == name:
                    matches.append(f"{path}:{node.lineno} {key}")
                    if len(matches) >= result_limit:
                        return "\n".join(matches + [f"最多返回 {result_limit} 项，请缩小检索范围"])
    if not matches:
        matches.append("未找到匹配的函数或方法")
    if skipped:
        matches.append(f"跳过 {skipped} 个无法解析的文件")
    return "\n".join(matches)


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
    schema("changed_symbols", "比较 Git HEAD 与工作区，列出已跟踪 Python 文件中增删改的函数和行号，不返回源码。", []),
    schema("find_symbol", "只知道函数或方法名时，跨文件查找定义路径及行号。", ["name"]),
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
        spec = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if not spec:
            raise ValueError("未知工具")
        required = set(spec["inputSchema"]["required"])
        if not isinstance(args, dict) or set(args) != required or not all(
            isinstance(v, str) and v.strip() for v in args.values()
        ):
            raise ValueError("请按工具定义提供非空字符串参数")
        if params["name"] == "changed_symbols":
            text = summary(changes(ROOT))
        elif params["name"] == "find_symbol":
            text = find_symbol(args["name"])
        elif params["name"] == "list_symbols":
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
