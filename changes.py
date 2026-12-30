"""List Python definitions touched by a Git change, without emitting source."""
import argparse
import ast
import json
import subprocess
from pathlib import Path


def git(root, *args):
    try:
        return subprocess.run(
            ["git", "--no-pager", *args], cwd=root, capture_output=True,
            stdin=subprocess.DEVNULL, check=True, timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("无法读取 Git 版本，请检查仓库和提交历史") from exc


def snapshot(root, path, mode, oid):
    if mode == "000000":
        return {}
    if mode not in {"100644", "100755"}:
        raise ValueError("跳过非普通文件")
    if oid.strip("0"):
        if int(git(root, "cat-file", "-s", oid)) > 2_000_000:
            raise ValueError("文件超过 2 MB")
        data = git(root, "cat-file", "blob", oid)
    else:
        file = root / path
        if file.is_symlink() or not file.resolve().is_relative_to(root) or not file.is_file():
            raise ValueError("工作区文件不可读")
        if file.stat().st_size > 2_000_000:
            raise ValueError("文件超过 2 MB")
        data = file.read_bytes()

    tree = ast.parse(data)
    definitions = {}

    def collect(body, prefix=""):
        for node in body:
            if isinstance(node, ast.ClassDef) and not prefix:
                collect(node.body, node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = prefix + node.name
                if key in definitions:
                    raise ValueError("重复定义，需核对原始差异")
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                definitions[key] = (ast.dump(node), start, node.end_lineno)
    collect(tree.body)
    return definitions


def compare(path, before, after):
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old and new and old[0] == new[0]:
            continue  # source ranges shifted, but the definition did not change
        kind = "added" if not old else "deleted" if not new else "modified"
        yield {"path": path, "symbol": name, "change": kind,
               "before": list(old[1:]) if old else None,
               "after": list(new[1:]) if new else None}


def changes(root, last_commit=False, limit=50):
    root = Path(root).resolve()
    refs = ["HEAD~1", "HEAD"] if last_commit else ["HEAD"]
    raw = git(root, "diff", "--raw", "-z", "--relative", "--no-abbrev",
              "--no-ext-diff", "--no-textconv", "--no-renames", *refs, "--", "*.py")
    fields = raw.rstrip(b"\0").split(b"\0") if raw else []
    result = {"changes": [], "notes": [], "truncated": len(fields) > 2 * limit}
    for i in range(0, min(len(fields), 2 * limit), 2):
        old_mode, new_mode, old_oid, new_oid, status = fields[i][1:].decode("ascii").split()
        path = fields[i+1].decode("utf-8", errors="replace")
        if status not in ("M", "A", "D") or "\ufffd" in path:
            result["notes"].append({"path": path, "reason": "路径或合并状态需手动核对"})
            continue
        try:
            before = snapshot(root, path, old_mode, old_oid)
            after = snapshot(root, path, new_mode, new_oid)
        except (OSError, SyntaxError, RuntimeError, UnicodeError, LookupError):
            result["notes"].append({"path": path, "reason": "无法读取或解析该文件"})
            continue
        except ValueError as exc:
            result["notes"].append({"path": path, "reason": str(exc)})
            continue
        touched = list(compare(path, before, after))
        if not touched:
            result["notes"].append({"path": path, "reason": "未发现函数级 AST 差异"})
        result["changes"].extend(touched)
    return result


def summary(report, max_chars=3500):
    lines = []
    for item in report["changes"]:
        start, end = item["after"] or item["before"]
        lines.append(f"{item['change']} {item['path']}:{start}-{end} {item['symbol']}")
    lines.extend(f"注意 {n['path']} {n['reason']}" for n in report["notes"])
    if report["truncated"]:
        lines.append("仅检查前 50 个 Python 文件")
    if not lines:
        return "没有已跟踪的 Python 文件改动"
    output = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > max_chars:
            output.append("结果过长，运行 python changes.py --json 查看本次扫描的完整记录")
            break
        output.append(line)
        used += len(line) + 1
    return "\n".join(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--last-commit", action="store_true", help="对比上一个提交与 HEAD")
    parser.add_argument("--json", action="store_true", help="输出变更前后的行号范围")
    args = parser.parse_args()
    try:
        report = changes(args.root, args.last_commit)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else summary(report))
