"""Client-side policy for the three symbol tools. Keep source out of audit events."""
import json
import sys
from datetime import datetime, timezone


def confirm(path, name):
    if not sys.stdin.isatty():
        return False
    print(f"允许本次返回 {path!r} 中 {name!r} 的源码？[y/N] ", end="", flush=True)
    try:
        return input().strip().lower() == "y"
    except EOFError:
        return False


def audit(event):
    print(json.dumps(event), file=sys.stderr, flush=True)


class ReviewedTools:
    """Wrap an initialized MCP client before registering it with NamiAgent."""

    def __init__(self, client, ask=confirm, emit=audit):
        self.client = client
        self.name = client.name
        self.ask = ask
        self.emit = emit
        self.sequence = 0

    def list_tools(self):
        return [t for t in self.client.list_tools()
                if t["name"] in ("find_symbol", "list_symbols", "read_symbol")]

    def call_tool(self, tool, arguments):
        self.sequence += 1
        event = {"time": datetime.now(timezone.utc).isoformat(), "seq": self.sequence,
                 "tool": "unknown", "decision": "deny", "status": "blocked"}
        try:
            if tool not in ("find_symbol", "list_symbols", "read_symbol"):
                return "Error: 工具不在允许列表中"
            event["tool"] = tool
            if tool == "read_symbol":
                if (not isinstance(arguments, dict) or set(arguments) != {"path", "name"}
                        or not all(isinstance(v, str) and v.strip() for v in arguments.values())):
                    return "Error: 读取源码需要路径和符号名"
                if not self.ask(arguments["path"], arguments["name"]):
                    return "Error: 未授权读取源码，请停止此操作"
                event["decision"] = "approved"
            else:
                event["decision"] = "automatic"
            event["status"] = "error"
            result = self.client.call_tool(tool, arguments)
            if not result.startswith("Error:"):
                event["status"] = "ok"
            return result
        finally:
            self.emit(event)

    def close(self):
        self.client.close()
