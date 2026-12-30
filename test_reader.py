import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import code_reader as reader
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
        self.assertEqual(len(replies[1]["result"]["tools"]),3)
        self.assertEqual(replies[2]["result"]["content"][0]["text"],"find\nStore.save")


if __name__ == "__main__":
    unittest.main()
