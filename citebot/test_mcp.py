"""MCP tools over the same core and the same billing gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from citebot.billing import create_key, reset_limits
from citebot.mcp_server import TOOLS, handle_message
from citebot.test_api import _pack


class McpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = {name: os.environ.get(name) for name in ("CITE_PACK", "BILLING_DB", "ORDERS_DB", "X402_MODE", "FREE_TIER_CALLS")}
        os.environ["CITE_PACK"] = str(self.root / "pack.db")
        os.environ["BILLING_DB"] = str(self.root / "billing.db")
        os.environ["ORDERS_DB"] = str(self.root / "orders.db")
        os.environ["X402_MODE"] = "demo"
        os.environ["FREE_TIER_CALLS"] = "1"
        reset_limits()
        _pack(self.root / "pack.db")
        _key, self.token = create_key("mcp")

    def tearDown(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_tools_and_a_paid_cite(self) -> None:
        names = [tool["name"] for tool in TOOLS]
        self.assertEqual(names, ["cite", "search", "match_document", "compare"])
        listed = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)
        self.assertEqual([tool["name"] for tool in listed["result"]["tools"]], names)
        init = handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            token=None,
        )
        self.assertIn("not a compliance opinion", init["result"]["instructions"])
        denied = handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "cite", "arguments": {"instrument": "GDPR", "article": "17"}}},
            token=None,
        )
        self.assertIn("error", denied)
        hit = handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "cite", "arguments": {"instrument": "GDPR", "article": "17"}}},
            token=self.token,
        )
        body = hit["result"]["structuredContent"]
        self.assertEqual(body["payment"], "free_tier")
        self.assertEqual(body["article"]["article"], "17")
        self.assertIn("not a compliance opinion", body["disclaimer"])
        from citebot.test_relevance import fake_find

        with mock.patch("citebot.relevance.find", side_effect=fake_find({"Auskunft": ["FADP 6"]})):
            blocked = handle_message(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "search", "arguments": {"query": "Auskunft"}}},
                token=self.token,
            )
        preview = blocked["result"]["structuredContent"]
        self.assertFalse(blocked["result"]["isError"])
        self.assertEqual(preview["payment"], "preview")
        self.assertEqual(preview["articles"][0]["preview"], "Auskunft")
        self.assertNotIn("Personendaten", json.dumps(preview))
        missed = handle_message(
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "cite", "arguments": {"instrument": "GDPR", "article": "99"}}},
            token=self.token,
        )
        self.assertEqual(missed["result"]["structuredContent"]["payment"], "miss")
        compared = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "compare", "arguments": {"eu": "GDPR 99", "ch": "FADP 99"}},
            },
            token=self.token,
        )
        self.assertFalse(compared["result"]["structuredContent"]["held"])
        self.assertFalse(compared["result"]["structuredContent"]["crosswalk"])

    def test_remote_mode_forwards_with_the_key_and_never_echoes_it(self) -> None:
        from citebot import mcp_server

        seen = {}

        class Reply:
            status_code = 200
            content = b"x"

            def json(self):
                return {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}

        def post(url, json=None, headers=None, timeout=None):
            seen.update(url=url, headers=headers, body=json)
            return Reply()

        answer = mcp_server.forward({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "https://host/mcp", "cite_secret", post=post)
        self.assertEqual(answer["result"], {"ok": True})
        self.assertEqual(seen["headers"]["Authorization"], "Bearer cite_secret")
        self.assertNotIn("cite_secret", json.dumps(answer))
        self.assertIsNone(mcp_server.forward({"jsonrpc": "2.0", "method": "notifications/initialized"}, "https://host/mcp", "", post=post))

        def broken(*args, **kwargs):
            raise OSError("down")

        failed = mcp_server.forward({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, "https://host/mcp", "k", post=broken)
        self.assertEqual(failed["error"]["code"], -32000)
        self.assertNotIn("down", json.dumps(failed))

    def test_stdio_initialize(self) -> None:
        message = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        env = os.environ.copy()
        env["CITE_API_KEY"] = self.token
        completed = subprocess.run(
            [sys.executable, "-m", "citebot.mcp"],
            input=message + "\n",
            text=True,
            capture_output=True,
            cwd=str(Path(__file__).resolve().parents[1]),
            env=env,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn(self.token, completed.stdout)
        answer = json.loads(completed.stdout)
        self.assertEqual(answer["result"]["serverInfo"]["name"], "Ocite")


if __name__ == "__main__":
    unittest.main()
