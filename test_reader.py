import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import code_reader as reader
from changes import changes, summary
from review import ReviewedTools


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.client = Mock()
        self.client.call_tool.return_value = "private source"
        self.ask = Mock(side_effect=[False, True, False])
        self.tools = ReviewedTools(self.client, self.ask, self.events.append)
        self.args = {"path": "private.py", "name": "secret"}

    def test_approval_only_applies_once(self):
        results = [self.tools.call_tool("read_symbol", self.args) for _ in range(3)]
        self.assertEqual([r.startswith("Error:") for r in results], [True, False, True])
        self.client.call_tool.assert_called_once_with("read_symbol", self.args)
        self.ask.assert_called_with("private.py", "secret")
        self.assertEqual([e["decision"] for e in self.events], ["deny", "approved", "deny"])
        self.assertEqual([e["seq"] for e in self.events], [1, 2, 3])
        for text in ["private", "secret"]:
            self.assertNotIn(text, json.dumps(self.events))

    def test_no_prompt_for_discovery_or_invalid_calls(self):
        self.client.list_tools.return_value = [{"name": "find_symbol"}, {"name": "other"}]
        self.assertEqual(self.tools.list_tools(), [{"name": "find_symbol"}])
        self.tools.call_tool("find_symbol", {"name": "save"})
        self.tools.call_tool("other", {})
        self.tools.call_tool("read_symbol", {**self.args, "extra": 1})
        self.ask.assert_not_called()
        self.client.call_tool.assert_called_once()
        self.assertEqual([e["status"] for e in self.events], ["ok", "blocked", "blocked"])

    def test_transport_failure_is_recorded(self):
        self.client.call_tool.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.tools.call_tool("list_symbols", {"path": "x.py"})
        self.assertEqual(self.events[0]["status"], "error")

    def test_no_terminal_blocks_read(self):
        with patch("sys.stdin.isatty", return_value=False):
            ReviewedTools(self.client, emit=self.events.append).call_tool("read_symbol", self.args)
        self.client.call_tool.assert_not_called()
        self.assertEqual(self.events[0]["status"], "blocked")


class SymbolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        ctx = patch.object(reader, "ROOT", self.root)
        ctx.start()
        self.addCleanup(ctx.stop)
        (self.root / "demo.py").write_text(
            "raise RuntimeError('never execute')\n@trace\nasync def find():\n    return 42\n"
            "class Store:\n    def save(self):\n        pass\n", encoding="utf-8")

    def test_symbols(self):
        self.assertEqual(reader.inspect_source("demo.py"), "find\nStore.save")

    def test_decorators(self):
        self.assertEqual(reader.inspect_source("demo.py", "find"),
                         "demo.py:2-4\n@trace\nasync def find():\n    return 42\n")

    def test_method(self):
        self.assertIn("demo.py:6-7", reader.inspect_source("demo.py", "Store.save"))

    def test_cross_file(self):
        sub = self.root / "src"
        sub.mkdir()
        (sub / "more.py").write_text("def save(): pass", encoding="utf-8")
        result = reader.handle("tools/call", {"name":"find_symbol","arguments":{"name":"save"}})
        self.assertEqual(result["content"][0]["text"].splitlines(),
                         ["demo.py:6 Store.save", "src/more.py:1 save"])
        self.assertEqual(reader.find_symbol("Store.save"), "demo.py:6 Store.save")

    def test_invalid_and_ignored_files(self):
        (self.root / "bad.py").write_text("def invalid(", encoding="utf-8")
        ignored = self.root / ".venv"
        ignored.mkdir()
        (ignored / "env.py").write_text("def save(): pass", encoding="utf-8")
        result = reader.find_symbol("save")
        self.assertIn("跳过 1", result)
        self.assertNotIn("env.py", result)
        self.assertIn("Store.save", result)

    def test_limits(self):
        self.assertIn("上限", reader.find_symbol("find", file_limit=0))
        self.assertIn("最多返回", reader.find_symbol("find", result_limit=1))
        with self.assertRaises(ValueError):
            reader.find_symbol("../file")

    def test_boundaries(self):
        for name in ["../outside.py", "demo.csv", "missing.py"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                reader.inspect_source(name)

    def test_invalid_arguments(self):
        for args in [{"path":"demo.py"}, {"path":"demo.py","name":"unknown"},
                     {"path":"demo.py","name":5}, {"path":"demo.py","name":"find","x":1}]:
            result = reader.handle("tools/call", {"name":"read_symbol", "arguments":args})
            self.assertTrue(result["isError"])

    def test_stdio(self):
        messages = [
            {"id":1, "method":"initialize", "params":{"protocolVersion":"2025-11-25"}},
            {"method":"notifications/initialized"},
            {"id":2, "method":"tools/list"},
            {"id":3, "method":"tools/call", "params":{"name":"list_symbols","arguments":{"path":"demo.py"}}},
        ]
        lines = "\n".join(json.dumps({"jsonrpc":"2.0", **msg}) for msg in messages)
        result = subprocess.run([sys.executable,"-X","utf8",reader.__file__,str(self.root)],
                                input=lines+"\n",capture_output=True,encoding="utf8",check=True,timeout=10)
        replies = list(map(json.loads,result.stdout.splitlines()))
        self.assertEqual([r["id"] for r in replies],[1,2,3])
        self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]},
                         {"find_symbol", "list_symbols", "read_symbol", "changed_symbols"})
        self.assertEqual(replies[2]["result"]["content"][0]["text"],"find\nStore.save")


class ChangeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.package = self.root / "包 one"
        self.package.mkdir()
        self.source = self.package / "api.py"
        self.source.write_text(
            "raise RuntimeError('must not execute')\n"
            "class Store:\n    @trace\n    async def save(self): return 1\n"
            "def old(): pass\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "-c", "commit.gpgSign=false", *args],
                       cwd=self.root, capture_output=True, check=True, timeout=10)

    def test_staged_and_unstaged_changes_with_old_lines(self):
        self.source.write_text("class Store:\n    @retry\n    async def save(self): return 1\n",
                               encoding="utf-8")
        self.git("add", ".")
        with self.source.open("a", encoding="utf-8") as f:
            f.write("def new(): pass\n")
        data = changes(self.root)
        records = {r["symbol"]: r for r in data["changes"]}
        self.assertEqual(records["Store.save"], {
            "symbol":"Store.save", "path":"包 one/api.py", "change":"modified",
            "before":[3, 4], "after":[2, 3]})
        self.assertEqual(records["old"]["change"], "deleted")
        self.assertIsNone(records["old"]["after"])
        self.assertEqual(records["new"]["change"], "added")
        self.assertIn("deleted 包 one/api.py:5-5 old", summary(data))

    def test_ignore_line_shifts_and_untracked_files(self):
        (self.root / "extra.py").write_text("def other(): pass")
        self.assertFalse(changes(self.root)["changes"])
        self.source.write_text("# comment\n" + self.source.read_text(encoding="utf-8"),
                               encoding="utf-8")
        result = changes(self.root)
        self.assertFalse(result["changes"])
        self.assertIn("AST", summary(result))

    def test_deletion_addition_and_commit_scope(self):
        self.source.unlink()
        (self.package / "new.py").write_text("def added(): pass")
        (self.root / "outside.py").write_text("def outside(): pass")
        self.git("add", "-A")
        self.git("commit", "-qm", "replace")
        self.assertFalse(changes(self.root)["changes"])
        result = changes(self.package, last_commit=True)
        self.assertEqual({r["symbol"] for r in result["changes"]}, {"added","old","Store.save"})
        self.assertTrue(changes(self.root, last_commit=True, limit=1)["truncated"])

    def test_unparseable_file_does_not_hide_other_changes(self):
        self.source.write_text("def broken(")
        (self.root / "ok.py").write_text("def ok(): pass")
        self.git("add", "ok.py")
        result = changes(self.root)
        self.assertEqual(result["notes"][0]["path"], "包 one/api.py")
        self.assertEqual(result["changes"][0]["symbol"], "ok")

    def test_mcp_returns_metadata_not_source_and_rejects_extra_arguments(self):
        self.source.write_text("def run(): return 'private body'")
        with patch.object(reader, "ROOT", self.root):
            params = {"name": "changed_symbols", "arguments": {}}
            answer = reader.handle("tools/call", params)["content"][0]["text"]
            self.assertIn("added 包 one/api.py:1-1 run", answer)
            self.assertNotIn("private body", answer)
            params["arguments"] = {"root": ".."}
            self.assertTrue(reader.handle("tools/call", params)["isError"])


if __name__ == "__main__":
    unittest.main()
