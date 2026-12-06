#!/usr/bin/env python3
"""tools/deepseek_mcp.py on the standard library (2026-12-06): a fake DeepSeek API on 127.0.0.1 answers, and the
server runs under `python3 -I -S` (no site-packages: if it imported openai or pydantic again, it would not start)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parent / "deepseek_mcp.py"


class FakeApi:
    """GET /models, GET /user/balance, POST /chat/completions; `plan` maps a model to the answers it gives in turn:
    (status, body dict, headers).  Every request is recorded."""

    def __init__(self):
        self.models = ["deepseek-flash", "deepseek-v4-pro"]
        self.plan: dict[str, list] = {}
        self.balance = (200, {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "19.50"}]}, {})
        self.requests = []
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, status, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                api.requests.append(("GET", self.path, self.headers.get("Authorization"), None))
                if self.path == "/models":
                    self.answer(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in api.models]})
                elif self.path == "/user/balance":
                    self.answer(*api.balance)
                else:
                    self.answer(404, {"error": {"message": "no such path"}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                api.requests.append(("POST", self.path, self.headers.get("Authorization"), body))
                todo = api.plan.get(body.get("model")) or [(404, {"error": {"message": "Model Not Exist"}}, {})]
                self.answer(*(todo.pop(0) if len(todo) > 1 else todo[0]))

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def chats(self):
        return [r for r in self.requests if r[0] == "POST"]


def ok(content="The answer.", reasoning="", finish="stop"):
    msg = {"role": "assistant", "content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    return (200, {"choices": [{"index": 0, "message": msg, "finish_reason": finish}]}, {})


class Server(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.addCleanup(self.api.srv.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def env(self, key="sk-test"):
        e = {"PATH": "/usr/bin:/bin", "XDG_CACHE_HOME": self.tmp.name, "DEEPSEEK_BASE_URL": self.api.url}
        if key:
            e["DEEPSEEK_API_KEY"] = key
        return e

    def run_server(self, *lines, args=(), key="sk-test"):
        r = subprocess.run([sys.executable, "-I", "-S", str(SERVER), *args], input="".join(json.dumps(l) + "\n" for l in lines),
                           capture_output=True, text=True, timeout=60, env=self.env(key))
        return r

    def ask(self, key="sk-test", **arguments):
        r = self.run_server({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "deepseek_reason", "arguments": {"prompt": "why?", **arguments}}}, key=key)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout.splitlines()[0])["result"]
        return res["content"][0]["text"], res["isError"]

    def test_starts_without_site_packages_and_lists_its_tool(self):
        r = self.run_server({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = [json.loads(l) for l in r.stdout.splitlines()]
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "deepseek-mcp")
        self.assertEqual([t["name"] for t in out[1]["result"]["tools"]], ["deepseek_reason"])

    def test_answer_with_thinking_and_model_line(self):
        self.api.plan["deepseek-flash"] = [ok("Use a Set.", reasoning="Lists are slow here.")]
        text, err = self.ask()
        self.assertFalse(err)
        self.assertEqual(text, "<think>\nLists are slow here.\n</think>\n\nUse a Set.\n\n[model: deepseek-flash]")
        _, path, auth, body = self.api.chats()[0]
        self.assertEqual((path, auth), ("/chat/completions", "Bearer sk-test"))
        self.assertEqual(body["thinking"], {"type": "enabled"})
        self.assertNotIn("tools", body)
        self.assertEqual(body["messages"], [{"role": "user", "content": "why?"}])

    def test_no_thinking_web_tools_system_prompt(self):
        self.api.plan["deepseek-flash"] = [ok("Done.", reasoning="hidden")]
        text, _ = self.ask(include_thinking=False, web=True, system="Be brief.", max_tokens=10)
        self.assertEqual(text, "Done.\n\n[model: deepseek-flash]")
        body = self.api.chats()[0][3]
        self.assertEqual(body["tools"], [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}])
        self.assertEqual(body["max_tokens"], 256)                    # clamped to 256..65536
        self.assertEqual(body["messages"][0], {"role": "system", "content": "Be brief."})

    def test_cut_off_note(self):
        self.api.plan["deepseek-flash"] = [ok("Partial", finish="length")]
        text, _ = self.ask(max_tokens=512)
        self.assertIn("Partial\n\n[cut off: the reply reached max_tokens (512)]", text)

    def test_an_unavailable_model_steps_down(self):
        self.api.plan["deepseek-flash"] = [(503, {"error": {"message": "Service Unavailable"}}, {"Retry-After": "0"})]
        self.api.plan["deepseek-v4-pro"] = [ok("From Pro.")]
        text, err = self.ask()
        self.assertFalse(err)
        self.assertTrue(text.startswith("From Pro."), text)
        self.assertIn("[model: deepseek-v4-pro; after deepseek-flash (Error code: 503 - Service Unavailable) failed]", text)
        self.assertEqual([r[3]["model"] for r in self.api.chats()], ["deepseek-flash"] * 3 + ["deepseek-v4-pro"])

    def test_rate_limit_is_tried_again_on_the_same_model(self):
        self.api.plan["deepseek-flash"] = [(429, {"error": {"message": "Rate limit"}}, {"Retry-After": "0"}), ok("Later.")]
        text, _ = self.ask()
        self.assertEqual(text, "Later.\n\n[model: deepseek-flash]")
        self.assertEqual(len(self.api.chats()), 2)

    def test_no_balance_stops_at_once(self):
        self.api.plan["deepseek-flash"] = [(402, {"error": {"message": "Insufficient Balance"}}, {})]
        text, err = self.ask()
        self.assertEqual(text, "DeepSeek API Error: Error code: 402 - Insufficient Balance")
        self.assertTrue(err)
        self.assertEqual(len(self.api.chats()), 1)

    def test_every_model_failed(self):
        self.api.plan["deepseek-flash"] = [ok("")]
        self.api.plan["deepseek-v4-pro"] = [(400, {"error": {"message": "bad request"}}, {})]
        text, err = self.ask()
        self.assertTrue(err)
        self.assertTrue(text.startswith("DeepSeek API Error: every model failed: deepseek-flash (empty reply); "
                                        "deepseek-v4-pro (Error code: 400 - bad request)"), text)

    def test_no_key(self):
        text, err = self.ask(key="")
        self.assertEqual(text, "Error: DEEPSEEK_API_KEY is not set in ~/.config/dl-ai/secrets.env.")
        self.assertTrue(err)
        self.assertEqual(self.api.requests, [])

    def test_only_listed_models_once_the_list_is_known(self):
        self.api.models = ["deepseek-v4.1-flash", "deepseek-flash", "deepseek-v4-pro"]
        self.api.plan["deepseek-v4.1-flash"] = [ok("Newest.")]
        text, _ = self.ask()
        self.assertEqual(text, "Newest.\n\n[model: deepseek-v4.1-flash]")
        cache = json.loads((Path(self.tmp.name) / "dl-ai" / "deepseek-models.json").read_text())
        self.assertEqual(cache, sorted(self.api.models))

    def test_check(self):
        r = self.run_server(args=["--check"])
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "DeepSeek: ready, balance 19.50 USD"))
        self.api.balance = (200, {"is_available": False, "balance_infos": [{"currency": "USD", "total_balance": "0.00"}]}, {})
        r = self.run_server(args=["--check"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot be used (0.00 USD)", r.stdout)
        self.api.balance = (401, {"error": {"message": "Authentication Fails"}}, {})
        r = self.run_server(args=["--check"])
        self.assertEqual((r.returncode, r.stdout.strip()),
                         (1, "DeepSeek: DeepSeek did not answer: Error code: 401 - Authentication Fails"))
        r = self.run_server(args=["--check"], key="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("DEEPSEEK_API_KEY is not set", r.stdout)

    def test_models(self):
        r = self.run_server(args=["--models"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["listed by the account: deepseek-flash, deepseek-v4-pro",
                                                 "auto (Flash) tries: deepseek-flash -> deepseek-v4-pro",
                                                 "deepseek-v4-pro (reviews) tries: deepseek-v4-pro -> deepseek-flash"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
