import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_reader as reader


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
        self.assertEqual(len(replies[1]["result"]["tools"]),2)
        self.assertEqual(replies[2]["result"]["content"][0]["text"],"find\nStore.save")


if __name__ == "__main__":
    unittest.main()
