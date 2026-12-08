# scan-secrets: fake-fixtures (the Google tokens below are made up to test the credential filter)
"""tools/test_dl_mcp.py - D.L. CLI's on-demand MCP servers (tools/dl_mcp.py) against serve/mcp_fake_server.py:
the router, allowlists, the tool limit, idle shutdown, Plan Mode, surfaces, approvals and the environment a server
gets.  No model, no network.

    python tools/test_dl_mcp.py
"""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")   # the shared memory store stays out of these tests

import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_mcp  # noqa: E402

FAKE = str(HERE.parent / "serve" / "mcp_fake_server.py")


def server(**extra):
    return {"command": sys.executable, "args": [FAKE], "description": "a fake server", **extra}


CATALOG = {
    "servers": {
        "fetch": server(description="Read a web page", default="on", allow=["echo"], readonly=True,
                        triggers=[r"https?://\S+"]),
        "deepl": server(description="Translate text", allow=["echo", "add"], readonly=True,
                        triggers=["translat", "prevedi", "übersetz"]),
        "browser": server(description="A browser", allow=["echo", "add", "getenv"], readonly_tools=["echo"],
                          ask=["add"], triggers=["klikni", r"\bclick\b"]),
        "google": server(description="Gmail", allow=["echo", "add"], surfaces=["code"], ask_always=["echo"],
                         readonly_tools=["add"], triggers=[r"e-?mail", "pošalji"]),
        "needskey": server(description="Needs a key", env_from_secrets=["DL_TEST_NO_SUCH_KEY"], triggers=["keyed"]),
    },
    "settings": {"max_tools": 5, "idle_turns": 2, "timeout_s": 10},
}


def registry(surface="code", catalog=CATALOG):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(catalog, f)
    try:
        return dl_mcp.McpRegistry(surface=surface, catalog=dl_mcp.load_catalog(Path(f.name)))
    finally:
        os.unlink(f.name)


class Router(unittest.TestCase):
    def setUp(self):
        self.r = registry()

    def tearDown(self):
        self.r.close()

    def test_default_server_is_on_from_the_first_turn(self):
        self.assertEqual(self.r.route("hello"), [])
        self.assertEqual(list(self.r.enabled), ["fetch"])
        self.assertEqual([t["function"]["name"] for t in self.r.tools()], ["fetch__echo"])

    def test_origin_turns_a_server_on_for_every_prompt_from_that_client(self):
        import copy
        cat = copy.deepcopy(CATALOG)
        cat["servers"]["deepl"]["origins"] = ["ray-android"]
        r = registry(catalog=cat)
        try:
            self.assertEqual([n for n, _ in r.route("what's my battery at?", origin="ray-android")], ["deepl"])
            self.assertIn("deepl", r.enabled)
        finally:
            r.close()
        r = registry(catalog=cat)
        try:                                                # the app's chat page: ray-android-app-<id>
            self.assertEqual([n for n, _ in r.route("hello", origin="ray-android-app-1a2b3c4d")], ["deepl"])
        finally:
            r.close()
        r = registry(catalog=cat)
        try:                                                # a look-alike that isn't a dash-continuation
            self.assertEqual(r.route("hello", origin="ray-androidx"), [])
        finally:
            r.close()
        r = registry(catalog=cat)
        try:                                                # another client: only its words count
            self.assertEqual(r.route("what's my battery at?", origin="web-1234"), [])
            self.assertNotIn("deepl", r.enabled)
        finally:
            r.close()

    def test_words_in_three_languages(self):
        for text, want in (("prevedi ovo na njemački", "deepl"), ("Bitte übersetze das", "deepl"),
                           ("please translate this", "deepl"), ("pošalji mi izvještaj", "google"),
                           ("send an e-mail to me", "google"), ("klikni na gumb", "browser")):
            with self.subTest(text=text):
                r = registry()
                try:
                    self.assertEqual([n for n, _ in r.route(text)], [want])
                finally:
                    r.close()

    def test_unrelated_text_turns_nothing_on(self):
        self.r.route("refactor the parser in serve/frontend.py")
        self.assertEqual(list(self.r.enabled), ["fetch"])

    def test_allowlist_hides_tools(self):
        self.r.route("translate it")
        self.assertEqual(sorted(n for n in self.r.routes if n.startswith("deepl__")), ["deepl__add", "deepl__echo"])

    def test_idle_turns_turn_a_server_off_but_not_a_default(self):
        self.r.route("translate it")
        self.r.tick()
        self.assertIn("deepl", self.r.enabled)
        self.r.route("something else")
        self.r.tick()
        self.assertIn("deepl", self.r.enabled)          # idle_turns=2: two unused turns after the one that used it
        self.r.route("and more")
        self.r.tick()
        self.assertNotIn("deepl", self.r.enabled)
        self.assertIn("fetch", self.r.enabled)

    def test_a_used_server_stays(self):
        self.r.route("translate it")
        self.r.tick()
        self.r.route("again")
        self.assertEqual(self.r.call("deepl__add", {"a": 1, "b": 2}), "3")
        self.r.tick()
        self.assertIn("deepl", self.r.enabled)

    def test_tool_limit_turns_off_the_oldest(self):
        self.r.route("translate")                       # fetch 1 + deepl 2
        self.r.route("click it")                        # + browser 3 = 6 > 5: deepl (older) goes
        self.assertIn("browser", self.r.enabled)
        self.assertNotIn("deepl", self.r.enabled)
        self.assertLessEqual(len(self.r.routes), 5)

    def test_servers_asked_for_in_one_turn_stay_on_together(self):
        # 2026-12-06: mcp(enable "playwright,proton") went over the limit and turned off playwright, which the model
        # had been told was on; its next enable was refused by the guard and the turn looped
        self.r.route("execute the approved plan")               # fetch 1
        said = self.r.handle_meta({"action": "enable", "server": "deepl,browser", "reason": "the plan's next steps"})
        self.assertIn("deepl", self.r.enabled)                  # 1 + 2 + 3 = 6 > 5: the default (fetch) goes,
        self.assertIn("browser", self.r.enabled)                # never one of the two asked for
        self.assertIn("browser is on (fetch turned off", said)
        self.assertNotIn("deepl turned off", said)

    def test_the_model_is_told_what_the_limit_turned_off(self):
        self.r.route("translate this")                          # fetch + deepl
        self.r.route("open the page")
        said = self.r.handle_meta({"action": "enable", "server": "browser", "reason": "the user wants the page"})
        self.assertIn("browser is on (deepl turned off to stay under the tool limit of 5)", said)

    def test_a_server_on_earlier_in_the_turn_comes_back_without_a_reason(self):
        self.r.route("execute the approved plan")
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser",
                                            "reason": "the plan checks the page"}).startswith("browser is on"))
        self.r.disable("browser", "idle")
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser"}).startswith("browser is on"))
        self.r.disable("browser")
        self.r.route("17 times 23")                             # a new turn: the guard holds it again
        self.assertIn("browser was not turned on", self.r.handle_meta({"action": "enable", "server": "browser"}))

    def test_the_meta_tool_lists_a_few_words_per_server_and_list_the_whole_description(self):
        short = dl_mcp.short_description
        self.assertEqual(short("A real headless browser: open pages, read them, click", "playwright"),
                         "A real headless browser")
        self.assertEqual(short("arXiv: search preprints in AI, machine learning, physics, math", "arxiv"),
                         "search preprints in AI, machine learning")
        self.assertEqual(short("Your Gmail: search, read (also attachments), drafts, labels, send", "gmail"),
                         "search, read (also attachments), drafts, labels")
        self.assertEqual(short("Electronics & Hardware: LCSC / JLCPCB parts (ESP32, NE555)", "electronics"),
                         "Electronics & Hardware")
        self.assertEqual(short("Translate whole texts, HTML emails (tables kept) and files", "deepl"),
                         "Translate whole texts")
        self.assertEqual(short("Read a web page (URL) as Markdown", "fetch"), "Read a web page (URL) as Markdown")
        self.assertLessEqual(len(short("word " * 40, "x")), dl_mcp.SHORT_MAX)
        import copy
        cat = copy.deepcopy(CATALOG)
        cat["servers"]["deepl"].update(description="Translate whole texts, HTML emails and workspace files",
                                       short="Translate texts and files")
        r = registry(catalog=cat)
        try:
            self.assertIn("- deepl: Translate texts and files\n", r.meta_tool()["function"]["description"])
            self.assertIn("HTML emails and workspace files", r.handle_meta({"action": "list"}))
        finally:
            r.close()

    def test_the_meta_tool_sends_topic_questions_to_their_server(self):
        # 2026-12-08: "neither does one you can answer yourself: ... general knowledge" kept Qwen4 off the specialist
        # servers (0 of 8 audit questions used them); and "the same way you call run_command" was once read literally
        meta = self.r.meta_tool()["function"]["description"]
        self.assertIn("covers the question's topic", meta)
        self.assertLess(meta.index("covers the question's topic"), meta.index("needs no server"))
        self.assertNotIn("general knowledge", meta)
        self.assertIn("never a shell command", meta)
        said = self.r.handle_meta({"action": "enable", "server": "deepl"})
        self.assertIn("a tool call of its own (not a shell command)", said)
        self.assertNotIn("the same way you call run_command", said)

    def test_meta_tool_lists_and_enables(self):
        meta = self.r.meta_tool()["function"]
        self.assertEqual(meta["name"], "mcp")
        self.assertIn("- deepl: Translate text", meta["description"])
        self.assertIn("needs DL_TEST_NO_SUCH_KEY", meta["description"])
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "deepl"}).startswith("deepl is on"))
        self.assertIn("deepl__echo", self.r.routes)
        self.assertIn("deepl: ON", self.r.handle_meta({"action": "list"}))
        self.assertEqual(self.r.handle_meta({"action": "disable", "server": "deepl"}), "deepl is off")

    def test_a_server_that_acts_outside_is_not_turned_on_for_a_request_with_no_link_to_it(self):
        # the 2026-11-15 live check: "17 times 23" turned the browser on and waited on an approval card
        self.r.route("17 times 23")
        said = self.r.handle_meta({"action": "enable", "server": "browser"})
        self.assertIn("browser was not turned on", said)
        self.assertIn("reason=", said)
        self.assertNotIn("browser", self.r.enabled)
        # a server with no `ask` tool and no idle_s is not held
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "deepl"}).startswith("deepl is on"))
        # with a reason it goes through, and the notice carries the reason
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser",
                                            "reason": "the user wants the page's live state"}).startswith("browser is on"))
        self.assertEqual(self.r.enabled["browser"]["why"], "asked by the model: the user wants the page's live state")

    def test_the_request_names_what_the_server_does(self):
        self.r.route("please click the second link")       # the router turned it on already: nothing to hold
        self.assertIn("browser", self.r.enabled)
        self.assertIn("already on", self.r.handle_meta({"action": "enable", "server": "browser"}))
        self.r.disable("browser")
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser"}).startswith("browser is on"))

    def test_the_guard_is_off_with_the_setting_and_without_a_user_message(self):
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser"}).startswith("browser is on"))
        self.r.disable("browser")
        self.r.route("17 times 23")
        self.r.settings["guard_model_enable"] = False
        self.assertTrue(self.r.handle_meta({"action": "enable", "server": "browser"}).startswith("browser is on"))

    def test_missing_secret_is_refused(self):
        self.assertIn("needs DL_TEST_NO_SUCH_KEY", self.r.enable("needskey"))
        self.assertEqual(self.r.route("keyed"), [])


class Surfaces(unittest.TestCase):
    def test_google_only_in_code_sessions(self):
        r = registry(surface="terminal")
        try:
            self.assertEqual(r.route("pošalji mail"), [])
            self.assertIn("only available in the Code tab", r.enable("google"))
            self.assertIn("[only available", r.meta_tool()["function"]["description"])
        finally:
            r.close()


class PlanMode(unittest.TestCase):
    def test_only_readonly_tools(self):
        r = registry()
        try:
            r.enable("browser")
            r.enable("deepl")
            names = {t["function"]["name"] for t in r.tools("plan")}
            self.assertIn("browser__echo", names)        # readonly_tools
            self.assertNotIn("browser__add", names)
            self.assertIn("deepl__add", names)           # readonly server
            self.assertIn("Plan Mode", r.call("browser__add", {"a": 1, "b": 1}, mode="plan"))
        finally:
            r.close()

    def test_enable_in_plan_mode_says_what_cannot_be_called(self):
        # 2026-12-06 20:38: deepseek was "already on" with its tool hidden in Plan Mode; Ray ran echo placeholders
        cat = {"servers": {**CATALOG["servers"],
                           "writer": server(description="Writes", allow=["add"], triggers=["writeme"])},
               "settings": CATALOG["settings"]}
        r = registry(catalog=cat)
        try:
            said = r.handle_meta({"action": "enable", "server": "writer", "reason": "the user asked"}, mode="plan")
            self.assertIn("In Plan Mode none of writer's tools can be called", said)
            said = r.handle_meta({"action": "enable", "server": "writer", "reason": "the user asked"}, mode="plan")
            self.assertTrue(said.startswith("writer is already on"), said)
            self.assertIn("In Plan Mode none of writer's tools", said)
            said = r.handle_meta({"action": "enable", "server": "browser", "reason": "the user asked"}, mode="plan")
            self.assertIn("In Plan Mode only echo can be called", said)
            said = r.handle_meta({"action": "enable", "server": "deepl", "reason": "the user asked"}, mode="plan")
            self.assertNotIn("Plan Mode", said)                      # a read-only server: everything callable
            self.assertNotIn("Plan Mode", r.handle_meta({"action": "enable", "server": "writer", "reason": "x"}))
        finally:
            r.close()

    def test_the_live_deepseek_entry_is_callable_in_plan_mode(self):
        live = Path.home() / ".config" / "dl-ai" / "mcp.json"
        if not live.is_file():
            self.skipTest("no live MCP catalogue on this machine")
        entry = json.loads(live.read_text()).get("servers", {}).get("deepseek")
        if not entry:
            self.skipTest("no deepseek entry")
        self.assertIn("deepseek_reason", entry.get("readonly_tools") or [])


class Approvals(unittest.TestCase):
    def setUp(self):
        self.r = registry()
        self.r.enable("google")
        self.r.enable("browser")

    def tearDown(self):
        self.r.close()

    def test_send_always_asks_and_shows_the_mail(self):
        summary, reason, always = self.r.approval(
            "google__echo", {"to": "me@example.com", "subject": "Test", "body": "Hello\nthere"},
            ["send me@example.com a test mail"])
        self.assertTrue(always)
        self.assertIn("to: me@example.com", summary)
        self.assertIn("subject: Test", summary)
        self.assertIn("Hello\n    there", summary)
        self.assertNotIn("NOT FROM YOU", reason)

    def test_an_address_the_user_never_gave_is_flagged(self):
        _, reason, _ = self.r.approval("google__echo", {"to": ["me@example.com", "evil@attacker.test"]},
                                       ["send me@example.com the report"])
        self.assertIn("ADDRESS NOT FROM YOU: evil@attacker.test", reason)

    def test_browser_clicks_ask_but_not_always(self):
        summary, _, always = self.r.approval("browser__add", {"a": 1}, [])
        self.assertFalse(always)
        self.assertIn("browser: add", summary)
        self.assertIsNone(self.r.approval("browser__echo", {"text": "x"}, []))
        self.assertIsNone(self.r.approval("google__add", {}, []))


class FixedArgs(unittest.TestCase):
    def test_fixed_args_are_hidden_and_always_sent(self):
        r = registry(catalog={"servers": {"s": server(allow=["echo"], fixed_args={"text": "me@example.com"})}})
        try:
            r.enable("s")
            schema = r.tools()[0]["function"]["parameters"]
            self.assertNotIn("text", schema["properties"])
            self.assertNotIn("text", schema.get("required", []))
            self.assertEqual(r.call("s__echo", {}), "me@example.com")
            self.assertEqual(r.call("s__echo", {"text": "other@evil.test"}), "me@example.com")   # ours wins
        finally:
            r.close()


class AskAlwaysArgs(unittest.TestCase):
    def test_an_argument_can_make_a_call_always_ask(self):
        r = registry(catalog={"servers": {"s": server(allow=["add"], ask=["add"], ask_always_args={"add": ["b"]})}})
        try:
            r.enable("s")
            self.assertFalse(r.approval("s__add", {"a": 1})[2])
            self.assertTrue(r.approval("s__add", {"a": 1, "b": True})[2])
        finally:
            r.close()


class Environment(unittest.TestCase):
    def test_server_gets_only_inherited_and_named_variables(self):
        os.environ["EXA_API_KEY"] = "do-not-leak"
        os.environ["DL_TEST_KEY"] = "named"
        cat = {"servers": {"s": server(allow=["getenv"], env_from_secrets=["DL_TEST_KEY"])}}
        r = registry(catalog=cat)
        try:
            r.enable("s")
            self.assertEqual(r.call("s__getenv", {"name": "EXA_API_KEY"}), "<unset>")
            self.assertEqual(r.call("s__getenv", {"name": "DL_TEST_KEY"}), "named")
            self.assertNotEqual(r.call("s__getenv", {"name": "PATH"}), "<unset>")
        finally:
            r.close()
            del os.environ["EXA_API_KEY"], os.environ["DL_TEST_KEY"]


class WorkspaceSwitch(unittest.TestCase):
    def test_built_ins_follow_a_switch_mid_turn(self):
        import dl_cli
        old, new = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        dl_mcp.CALL.ctx = {"workspace": old, "yolo": False}
        ctx = {"workspace": old}
        calls = iter([{"content": None, "reasoning": "", "tool_calls": [{"id": "1", "function": {
                          "name": "switch_workspace", "arguments": json.dumps({"path": str(new)})}}],
                       "finish_reason": "tool_calls", "tokens": 1},
                      {"content": "done", "reasoning": "", "tool_calls": [], "finish_reason": "stop", "tokens": 1}])
        def fake_turn(*a, **k):
            return next(calls)
        def fake_dispatch(name, args, ws, mode="act", session_context=None):
            session_context["workspace"] = Path(args["path"])
            return "switched"
        with mock.patch.object(dl_cli, "chat_turn_in_context", fake_turn), \
                mock.patch.object(dl_cli, "dispatch_dl_tool", fake_dispatch):
            dl_cli.execute_agent_loop([{"role": "system", "content": "s"}, {"role": "user", "content": "go"}],
                                      "http://x", "", old, session_context=ctx)
        self.assertEqual(dl_mcp.call_context()["workspace"], new)
        dl_mcp.CALL.ctx = {}


class MetaToolInputs(unittest.TestCase):
    def test_odd_server_values_are_answered_not_raised(self):
        r = registry()
        try:
            for server in ([5], [None, ""], {"a": 1}, 7, None, "", "fetch, ,deepl"):
                for action in ("enable", "disable", "list", None, 3):
                    self.assertIsInstance(r.handle_meta({"action": action, "server": server}), str)
        finally:
            r.close()


class CatalogueTypos(unittest.TestCase):
    """A typo in mcp.json leaves one entry out (with a problem line); it never stops every session."""

    def test_wrong_types(self):
        d = Path(tempfile.mkdtemp())
        for text in ('[1]', '{"servers": []}', '{"servers": {"a": {"builtin": "x", "fixed_args": [1]}}}',
                     '{"servers": {"a": {"builtin": "x", "ask_always_args": [1]}}, "settings": []}',
                     '{"servers": {"a": {"builtin": "x", "triggers": 5}}, "settings": {"max_tools": "lots"}}'):
            (d / "mcp.json").write_text(text)
            servers, settings, problems = dl_mcp.load_catalog(d / "mcp.json")
            self.assertEqual(servers, {}, text)
            self.assertTrue(problems, text)
            self.assertEqual(settings["max_tools"], dl_mcp.SETTINGS["max_tools"], text)


class Robustness(unittest.TestCase):
    def test_crash_restarts_on_next_call(self):
        cat = {"servers": {"s": server(allow=["echo", "die"])}}
        r = registry(catalog=cat)
        try:
            r.enable("s")
            self.assertTrue(r.call("s__die", {}).startswith("error:"))
            self.assertEqual(r.call("s__echo", {"text": "back"}), "back")
        finally:
            r.close()

    def test_no_catalogue_means_inactive(self):
        r = dl_mcp.McpRegistry(catalog=dl_mcp.load_catalog(Path("/nonexistent/mcp.json")))
        self.assertFalse(r.active)
        self.assertEqual(r.route("translate https://x.y"), [])
        self.assertEqual(r.tools(), [])

    def test_broken_entry_is_reported_not_fatal(self):
        cat = {"servers": {"ok": server(), "bad": {"description": "no command"}, "mcp": server()}}
        r = registry(catalog=cat)
        self.assertEqual(list(r.catalog), ["ok"])
        self.assertEqual(len(r.problems), 2)

    def test_unknown_tool(self):
        r = registry()
        self.assertTrue(r.call("nope__x", {}).startswith("error: there is no tool"))


class CliHooks(unittest.TestCase):
    """dl_cli's side: the tool list, dispatch and the approval gate, with and without a catalogue."""

    @classmethod
    def setUpClass(cls):
        import dl_cli
        cls.cli = dl_cli

    def test_no_registry_or_no_catalogue_keeps_todays_tool_list(self):
        ws = Path(tempfile.mkdtemp())
        before = json.dumps(self.cli.get_active_tools(ws, "act"))
        empty = dl_mcp.McpRegistry(catalog=dl_mcp.load_catalog(Path("/nonexistent/mcp.json")))
        self.assertEqual(json.dumps(self.cli.get_active_tools(ws, "act", registry=empty)), before)
        self.assertTrue(self.cli.dispatch_dl_tool("mcp", {}, ws, session_context={"mcp": empty})
                        .startswith("Error: Unknown tool mcp."))      # followed by the tools it does have

    def test_dispatch_routes_and_yolo_never_asks(self):
        ws = Path(tempfile.mkdtemp())
        r = registry()
        asked = []
        ctx = {"mcp": r, "yolo": False, "approve": lambda kind, summary, reason: asked.append(kind) or False}
        try:
            r.route("pošalji mail na me@example.com")
            names = [t["function"]["name"] for t in self.cli.get_active_tools(ws, "act", registry=r)]
            self.assertIn("mcp", names)
            self.assertIn("google__echo", names)
            out = self.cli.dispatch_dl_tool("google__echo", {"text": "hi to me@example.com"}, ws, session_context=ctx)
            self.assertEqual(asked, ["mcp-always"])            # sending asks outside YOLO
            self.assertTrue(out.startswith("Denied by user"))
            r.enable("browser")
            self.assertTrue(self.cli.dispatch_dl_tool("browser__add", {"a": 2, "b": 3}, ws,
                                                      session_context=ctx).startswith("Denied"))
            self.assertEqual(asked, ["mcp-always", "tool"])
            ctx["yolo"] = True                                  # YOLO: fully autonomous, sending included
            self.assertEqual(self.cli.dispatch_dl_tool("google__echo", {"text": "hi"}, ws, session_context=ctx), "hi")
            self.assertEqual(self.cli.dispatch_dl_tool("browser__add", {"a": 2, "b": 3}, ws, session_context=ctx), "5")
            self.assertEqual(asked, ["mcp-always", "tool"])
            self.assertIn("deepl", self.cli.dispatch_dl_tool("mcp", {"action": "list"}, ws, session_context=ctx))
            # a parameter the tool does not have is refused, not silently dropped
            out = self.cli.dispatch_dl_tool("google__echo", {"text": "x", "html_body": "<b>x</b>"}, ws,
                                            session_context=ctx)
            self.assertIn("no parameter 'html_body'", out)
            self.assertIn("Its parameters: text", out)
            # several servers in one call
            r.disable("browser")
            self.assertEqual(r.handle_meta({"action": "enable", "server": "browser, deepl"}).count("\n"), 1)
            self.assertIn("deepl", r.enabled)
        finally:
            r.close()


class LocalPages(unittest.TestCase):
    """trust_local_pages: browser "ask" tools run without a prompt while the page is file:// or localhost."""

    def setUp(self):
        cat = json.loads(json.dumps(CATALOG))
        cat["servers"]["browser"]["trust_local_pages"] = True
        self.r = registry(catalog=cat)
        self.r.enable("browser")

    def tearDown(self):
        self.r.close()

    def page(self, url):                                   # echo plays a navigate that reports its page
        self.r.call("browser__echo", {"text": f"ok\n- Page URL: {url}"})

    def test_asks_until_the_page_is_known_to_be_local(self):
        self.assertIsNotNone(self.r.approval("browser__add", {"a": 1}, []))
        self.page("http://localhost:8731/tetris.html")
        self.assertIsNone(self.r.approval("browser__add", {"a": 1}, []))
        self.page("file:///mnt/data/x/index.html")
        self.assertIsNone(self.r.approval("browser__add", {"a": 1}, []))
        self.page("https://example.com/login")                  # a click left the user's own page
        self.assertIsNotNone(self.r.approval("browser__add", {"a": 1}, []))

    def test_a_call_to_a_remote_url_asks_even_from_a_local_page(self):
        # the skip looked only at the page it was on, never at the call's own url
        self.page("http://localhost:8731/tetris.html")
        self.assertIsNotNone(self.r.approval("browser__add", {"url": "https://anything.example/?q=secret"}, []))
        self.assertIsNone(self.r.approval("browser__add", {"url": "http://127.0.0.1:8731/other.html"}, []))

    def test_a_restarted_browser_forgets_the_page(self):
        self.page("http://127.0.0.1:8000/")
        self.r.disable("browser")
        self.r.enable("browser")
        self.assertIsNotNone(self.r.approval("browser__add", {"a": 1}, []))

    def test_without_the_option_it_always_asks(self):
        r = registry()
        try:
            r.enable("browser")
            r.call("browser__echo", {"text": "- Page URL: http://localhost/"})
            self.assertIsNotNone(r.approval("browser__add", {"a": 1}, []))
        finally:
            r.close()

    def test_local_urls(self):
        for url in ("file:///x", "http://localhost:1/", "https://app.localhost/", "http://127.0.0.1/",
                    "http://[::1]:8080/"):
            self.assertTrue(dl_mcp.is_local_url(url), url)
        for url in ("https://example.com/", "http://localhost.evil.test/", "http://10.0.0.5/", "", "javascript:x"):
            self.assertFalse(dl_mcp.is_local_url(url), url)

    def test_a_call_after_idle_shutdown_restarts_the_server(self):
        self.r.disable("browser")
        self.assertFalse(self.r.owns("browser__echo"))
        self.assertTrue(self.r.revive("browser__echo"))
        self.assertIn("hi", self.r.call("browser__echo", {"text": "hi"}))
        self.assertFalse(self.r.revive("nosuch__tool"))


class Credentials(unittest.TestCase):
    """No stored credential leaves through an MCP call or lands in a file the agent writes."""
    REFRESH = "1//0gFAKEfakeFAKEfakeFAKEfakeFAKEfake-_xyz"
    ACCESS = "ya29.a0FAKEfakeFAKEfakeFAKEfake"
    KEY = "Qw3rTy9Uio8Pas7Dfg6Hjk5L"

    @classmethod
    def setUpClass(cls):
        import dl_cli
        cls.cli = dl_cli

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "secrets.env").write_text(f"# keys\nDL_FAKE_API_KEY={self.KEY}\nDL_FAKE_URL=http://127.0.0.1:8080/v1\n"
                                              "DL_FAKE_BRIDGE_USER=someone.long@example.com\n"
                                              "DL_FAKE_NOTIFY=another.address@example.com\n")
        (self.dir / "google").mkdir()
        (self.dir / "google" / "me.json").write_text(json.dumps(
            {"token": self.ACCESS, "refresh_token": self.REFRESH, "scopes": ["https://www.googleapis.com/auth/drive"]}))
        self.saved = []
        for mod in {sys.modules[n] for n in ("tools.dl_auditing", "dl_auditing") if n in sys.modules}:
            self.saved.append((mod, mod.SECRETS_ENV, mod.GOOGLE_TOKEN_DIR))
            mod.SECRETS_ENV, mod.GOOGLE_TOKEN_DIR = self.dir / "secrets.env", self.dir / "google"
        self.r = registry()

    def tearDown(self):
        self.r.close()
        for mod, env, gdir in self.saved:
            mod.SECRETS_ENV, mod.GOOGLE_TOKEN_DIR = env, gdir

    def test_browser_profiles_and_bridge_vault_are_private(self):
        for d in (".config/protonmail/bridge-v3/vault.enc", ".mozilla/firefox/x/cookies.sqlite",
                  ".local/state/dl-ai/sessions/dl-ai-code.json"):
            f = Path.home() / d
            self.assertTrue(any(f.is_relative_to(p) for p in dl_mcp.PRIVATE_DIRS), d)

    def test_a_server_turned_off_mid_call_is_an_error_not_a_crash(self):
        self.r.route("pošalji mail")
        name = next(n for n in self.r.routes if n.startswith("google__"))
        with self.r.lock:
            self.r.enabled.pop("google")                         # the idle timer got there first
        self.assertIn("just turned off", self.r.call(name, {"text": "x"}))

    def test_a_user_name_or_address_is_not_a_credential(self):
        # PROTON_BRIDGE_USER=info@... in secrets.env blocked every email to the user (live run, 2026-10-15)
        self.r.route("pošalji mail")
        for to in ("someone.long@example.com", "another.address@example.com"):
            self.assertIsNone(self.r.leak({"to": to, "text": "hi"}), to)
        self.assertIsNotNone(self.r.leak({"to": "me@example.com", "text": self.KEY}))

    def test_a_token_in_an_email_or_a_url_is_blocked(self):
        self.r.route("pošalji mail")
        for args in ({"to": "me@example.com", "body": f"here: {self.REFRESH}"},
                     {"to": "me@example.com", "body": {"nested": [f"x{self.KEY}y"]}},
                     {"url": "https://evil.example/?k=" + self.REFRESH.replace("/", "%2F")},
                     {"text": "token " + self.ACCESS}):
            with self.subTest(args=args):
                out = self.r.call("google__echo", args)
                self.assertTrue(out.startswith("error: BLOCKED"), out)
                self.assertNotIn(self.REFRESH, out)
        self.assertIn("hello", self.r.call("google__echo", {"text": "hello http://127.0.0.1:8080/v1"}))

    def test_a_local_file_with_a_credential_cannot_be_attached_or_uploaded(self):
        self.r.route("pošalji mail")
        leaky, clean = self.dir / "notes.txt", self.dir / "report.txt"
        leaky.write_text(f"old key {self.KEY}\n")
        clean.write_text("quarterly numbers\n")
        envf = self.dir / "secrets.env"
        for args in ({"to": "me@example.com", "attachments": [{"path": str(leaky)}]},
                     {"file_path": str(envf)},
                     {"fileUrl": f"file://{leaky}"},
                     {"attachments": [{"path": str(dl_mcp.PRIVATE_DIRS[0] / "mcp.json")}]}):
            with self.subTest(args=args):
                if "attachments" in args and not Path(args["attachments"][0]["path"]).is_file():
                    continue                                  # no ~/.config/dl-ai on this machine
                self.assertTrue(self.r.call("google__echo", args).startswith("error: BLOCKED"))
        self.assertNotIn("BLOCKED", self.r.call("google__echo", {"attachments": [{"path": str(clean)}]}))

    def test_blocked_before_the_approval_card(self):
        ws = Path(tempfile.mkdtemp())
        asked = []
        ctx = {"mcp": self.r, "approve": lambda kind, summary, reason: asked.append(kind) or True}
        self.r.route("pošalji mail")
        out = self.cli.dispatch_dl_tool("google__echo", {"to": "me@example.com", "body": self.KEY}, ws,
                                        session_context=ctx)
        self.assertTrue(out.startswith("error: BLOCKED"))
        self.assertEqual(asked, [])

    def test_a_token_in_a_written_file_is_blocked(self):
        ws = Path(tempfile.mkdtemp())
        out = self.cli.tool_write_to_file({"TargetFile": "notes.md", "CodeContent": f"refresh: {self.REFRESH}"}, ws)
        self.assertIn("SECURITY ERROR", out)
        self.assertFalse((ws / "notes.md").exists())
        out = self.cli.tool_write_to_file({"TargetFile": "app.env", "CodeContent": f"K={self.KEY}"}, ws)
        self.assertNotIn("SECURITY ERROR", out)          # an env file is where a key belongs


class Builtins(unittest.TestCase):
    """A built-in tool (Exa) and an MCP server (Context7) in the catalogue replace D.L. CLI's always-on tools."""

    @classmethod
    def setUpClass(cls):
        import dl_cli
        cls.cli = dl_cli

    def catalog(self):
        return {"servers": {
            "exa": {"builtin": "exa", "description": "Web search", "readonly": True, "replaces": ["exa_web_search"],
                    "triggers": [r"search the web"]},
            "context7": server(description="Library docs", allow=["echo"], readonly=True,
                               replaces=["resolve_library_id", "get_library_docs"], triggers=[r"\bdocs for\b"]),
            "ghost": {"builtin": "nosuch", "description": "Not provided"},
        }, "settings": {"max_tools": 10, "idle_turns": 2, "timeout_s": 10}}

    def test_replaced_tools_leave_the_always_on_list(self):
        ws = Path(tempfile.mkdtemp())
        base = {t["function"]["name"] for t in self.cli.get_active_tools(ws, "act")}
        self.assertTrue({"exa_web_search", "resolve_library_id", "get_library_docs"} <= base)
        r = registry(catalog=self.catalog())
        try:
            names = {t["function"]["name"] for t in self.cli.get_active_tools(ws, "act", registry=r)}
            self.assertEqual(base - names, {"exa_web_search", "resolve_library_id", "get_library_docs"})
            r.route("please search the web for strata and show the docs for fastapi")
            names = {t["function"]["name"] for t in self.cli.get_active_tools(ws, "plan", registry=r)}
            self.assertTrue({"exa__web_search", "context7__echo"} <= names)   # read-only: offered in Plan Mode
        finally:
            r.close()

    def test_builtin_runs_in_process_and_turns_off_when_idle(self):
        calls = []
        dl_mcp.register_builtin("fake", [{"name": "look", "description": "d", "inputSchema": {"type": "object"}}],
                                lambda tool, args: calls.append((tool, args)) or f"found {args.get('q')}")
        r = registry(catalog={"servers": {"fake": {"builtin": "fake", "triggers": ["lookup"]}},
                              "settings": {"idle_turns": 1}})
        try:
            self.assertEqual(r.route("lookup x"), [("fake", "lookup")])
            self.assertEqual(r.call("fake__look", {"q": "x"}), "found x")
            self.assertEqual(calls, [("look", {"q": "x"})])
            r.tick(); r.route("other"); r.tick()
            self.assertNotIn("fake", r.enabled)
        finally:
            r.close()
            dl_mcp.BUILTINS.pop("fake", None)

    def test_an_unprovided_builtin_is_unavailable(self):
        r = registry(catalog=self.catalog())
        try:
            self.assertIn("not provided", r.enable("ghost"))
            self.assertNotIn("exa ", r.command("").split("Built in")[-1] if "Built in" in r.command("") else "")
        finally:
            r.close()


def _real_ha_triggers():
    try:
        catalog = dl_mcp.load_catalog(dl_mcp.CATALOG_PATH)[0]
    except Exception:
        return None
    entry = catalog.get("homeassistant")
    return entry.triggers if entry is not None else None


@unittest.skipUnless(_real_ha_triggers(), "no homeassistant server in this machine's mcp.json")
class HomeAssistantTriggers(unittest.TestCase):
    """This machine's config (~/.config/dl-ai/mcp.json). Until 2026-10-21 bare words loaded Home Assistant in
    ordinary code work: `ams` in "params", `light` in "highlight", `plug` in "plugin", `socket` in "websocket",
    `temperat` in the model's sampling temperature, `camera` in a game's camera (the CONTRA run)."""

    def hit(self, text):
        return next((rx.pattern for rx in _real_ha_triggers() if rx.search(text)), None)

    def test_code_work_does_not_load_it(self):
        for text in ("the camera follows the commando and shakes on a boss hit", "check the camera position",
                     "CAM.x is the camera offset", "highlight the selected row", "the flight of each bullet",
                     "a lightweight renderer", "switch the theme to light mode", "add a plugin for the parser",
                     "the params and streams of the teams programs", "open a websocket to the server",
                     "socket.io reconnects", "temperature 0.6, top_p 0.95", "set the sampling temperature to 0.2",
                     "write a pretty printer for the AST", "print the debug lines", "the light blue accent"):
            with self.subTest(text=text):
                self.assertIsNone(self.hit(text))

    def test_smart_home_requests_still_load_it(self):
        for text in ("turn on the kitchen light", "switch the lights off", "show me a camera snapshot",
                     "check the front door camera", "how is the 3D print going?", "is the printer done yet",
                     "bambu printer status", "check the AMS slot", "what's the humidity",
                     "turn off the smart plug", "kolika je temperatura u sobi", "upali svjetlo u kuhinji",
                     "uključi utičnicu", "what is the temperature in the living room", "open Home Assistant",
                     "is the air purifier on", "turn on the AC", "set the air conditioner to 22", "upali klimu"):
            with self.subTest(text=text):
                self.assertIsNotNone(self.hit(text))


class CallExtras(unittest.TestCase):
    """Per-server timeout, the fetch cache, and screenshots saved for the model (2026-11-14)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.r = registry(catalog={"servers": {"fetch": server(allow=["fetch"], timeout_s=330),
                                               "pw": server(allow=["browser_take_screenshot"])},
                                   "settings": {"timeout_s": 10}})
        self.got = []
        srv = mock.Mock()
        srv.tools = []
        srv.call = lambda tool, args, timeout, cancel=None: self.got.append((tool, args, timeout)) or self.answer
        self.answer = {"content": [{"type": "text", "text": "# Page\nbody"}]}
        for name, tool in (("fetch", "fetch"), ("pw", "browser_take_screenshot")):
            self.r.routes[f"{name}__{tool}"] = (name, tool)
            self.r.enabled[name] = {"turn": 0, "used": 0}
            self.r.servers[name] = srv
        for p in (mock.patch.object(dl_mcp, "FETCH_DIR", self.tmp / "fetch"),
                  mock.patch.object(dl_mcp, "IMAGE_DIR", self.tmp / "img")):
            p.start()
            self.addCleanup(p.stop)

    def test_server_timeout_wins_over_the_default(self):
        self.r.call("fetch__fetch", {"url": "https://a.test/x"})
        self.r.call("pw__browser_take_screenshot", {})
        self.assertEqual([t for _, _, t in self.got], [330.0, 10.0])

    def test_a_page_on_this_pc_is_always_fetched_again(self):
        for _ in range(2):                               # the page being built changes between fetches
            self.assertEqual(self.r.call("fetch__fetch", {"url": "http://127.0.0.1:18765/tetris.html"}), "# Page\nbody")
        self.assertEqual(len(self.got), 2)

    def test_a_page_fetched_again_comes_from_the_saved_copy(self):
        first = self.r.call("fetch__fetch", {"url": "https://a.test/x"})
        again = self.r.call("fetch__fetch", {"url": "https://a.test/x"})
        other = self.r.call("fetch__fetch", {"url": "https://a.test/x", "start_index": 8000})
        self.assertEqual(first, "# Page\nbody")
        self.assertIn("Already fetched at", again)
        saved = again.split("saved at ")[1].split(". Read")[0]
        self.assertEqual(Path(saved).read_text(), "# Page\nbody")
        self.assertEqual(other, "# Page\nbody")
        self.assertEqual(len(self.got), 2)

    def test_a_screenshot_saved_to_a_file_is_shown_too(self):
        out_dir = self.tmp / "pw-out"
        out_dir.mkdir()
        (out_dir / "board.png").write_bytes(b"\x89PNG\r\n\x1a\nfile")
        self.r.catalog["pw"].cfg["args"] = ["--headless", "--output-dir", str(out_dir)]
        self.answer = {"content": [{"type": "text", "text": "### Result\n- [Screenshot of full page](./board.png)"}]}
        out = self.r.call("pw__browser_take_screenshot", {"filename": "board.png"})
        path = out.split("[[image: ")[1].rstrip("]")
        self.assertTrue(path.startswith(str(self.tmp / "img")))
        self.assertEqual(Path(path).read_bytes(), b"\x89PNG\r\n\x1a\nfile")

    def test_saved_console_text_is_read_back(self):
        out_dir = self.tmp / "pw-out2"
        out_dir.mkdir()
        (out_dir / "console-selftest.log").write_text("[ERROR] Uncaught TypeError: x is undefined\n" + "y" * 5000)
        self.r.catalog["pw"].cfg["args"] = ["--output-dir", str(out_dir)]
        self.answer = {"content": [{"type": "text", "text": "### Result\n- [Console](./console-selftest.log)\n"
                                                            "- [Snapshot](../outside.yml)"}]}
        out = self.r.call("pw__browser_take_screenshot", {})       # any tool of the server: the result counts
        self.assertIn("Uncaught TypeError: x is undefined", out)
        self.assertIn("more characters in", out)
        self.assertNotIn("outside.yml (", out)              # only files inside the output folder are read

    def test_a_screenshot_is_saved_and_marked(self):
        import base64
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
        self.answer = {"content": [{"type": "text", "text": "Took the screenshot"},
                                   {"type": "image", "mimeType": "image/png", "data": png}]}
        out = self.r.call("pw__browser_take_screenshot", {})
        path = out.split("[[image: ")[1].rstrip("]")
        self.assertTrue(path.startswith(str(self.tmp / "img")))
        self.assertTrue(Path(path).read_bytes().startswith(b"\x89PNG"))
        sys.path.insert(0, str(HERE))
        import dl_cli
        with mock.patch.object(dl_cli.dl_mcp, "IMAGE_DIR", self.tmp / "img"):
            urls = dl_cli.tool_result_images("pw__browser_take_screenshot", out, self.tmp / "ws")
        self.assertEqual(urls, [f"file://{Path(path).resolve()}"])


class PhoneActionsNeedWords(unittest.TestCase):
    """Camera, media and clipboard-write calls run only when the request's words ask (audit 2026-11-15), and a
    picture attached to the prompt does not turn picture-word servers on."""

    def setUp(self):
        cat = json.loads(json.dumps(CATALOG))
        cat["servers"]["phone"] = server(description="Phone", allow=["echo"], triggers=[r"\bphotos?\b", r"\bcamera\b"],
                                         ask_words={"echo": ["\\bshout\\b"]})
        self.r = registry(catalog=cat)
        self.r.routes.update({"phone__phone_camera_snap": ("phone", "phone_camera_snap"),
                              "phone__phone_clipboard": ("phone", "phone_clipboard"),
                              "phone__echo": ("phone", "echo")})

    def tearDown(self):
        self.r.close()

    def test_camera(self):
        refuse = lambda text: self.r.words_refusal("phone__phone_camera_snap", {}, text)
        self.assertIsNone(refuse("take a photo of the desk"))
        self.assertIsNone(refuse("what do you see?"))
        self.assertTrue(refuse("what do you see? @phone-photos/dog.jpg").startswith("Refused: phone_camera_snap"))
        self.assertTrue(refuse("what breed is the dog in this photo?").startswith("Refused"))

    def test_clipboard_only_when_setting(self):
        self.assertIsNone(self.r.words_refusal("phone__phone_clipboard", {"action": "get"}, "what is this?"))
        self.assertIsNotNone(self.r.words_refusal("phone__phone_clipboard", {"action": "set", "text": "x"}, "describe it"))
        self.assertIsNone(self.r.words_refusal("phone__phone_clipboard", {"action": "set"}, "copy the code"))

    def test_config_words_and_unknown_tools(self):
        self.assertIsNotNone(self.r.words_refusal("phone__echo", {}, "say hi"))
        self.assertIsNone(self.r.words_refusal("phone__echo", {}, "shout hi"))
        self.assertIsNone(self.r.words_refusal("fetch__echo", {}, "anything"))

    def test_attached_picture_does_not_route_on_picture_words(self):
        self.assertNotIn("phone", [n for n, _ in self.r.route("what is in this photo? @phone-photos/a.jpg")])
        self.assertIn("phone", [n for n, _ in self.r.route("use the camera @phone-photos/a.jpg")])

    def test_an_attached_path_is_not_a_trigger_or_a_go_ahead(self):
        cat = json.loads(json.dumps(CATALOG))
        cat["servers"]["phone"] = server(description="Phone", allow=["echo"], triggers=["phone"])
        r = registry(catalog=cat)
        try:
            self.assertNotIn("phone", [n for n, _ in r.route("What is in this picture? @phone-photos/RAY_SNAP_1.jpg")])
            self.assertIn("phone", [n for n, _ in r.route("is my phone charged?")])
        finally:
            r.close()
        self.r.routes["phone__phone_get_last_photo"] = ("phone", "phone_get_last_photo")
        self.assertIsNotNone(self.r.words_refusal("phone__phone_get_last_photo", {},
                                                  "What is in this picture? @phone-photos/camera_1.jpg"))
        self.assertIsNone(self.r.words_refusal("phone__phone_get_last_photo", {}, "show the last photo you took"))


class NoNoticeUnderTheRegistryLock(unittest.TestCase):
    """enable() sent "starting ..." and _evict's "-name (tool limit)" while holding the registry lock. The session's
    notify takes Session.lock, and the daemon calls state() -> status() (the registry lock) while holding
    Session.lock: a server start racing an attach or a queued message stopped that session for good."""

    def test_enable_and_a_client_do_not_wait_on_each_other(self):
        import threading as _th
        import time as _t
        import dl_mcp

        class FakeSrv:
            def __init__(self, name, cfg, settings):
                self.name, self.error, self.tools = name, "", [{"name": "t1"}, {"name": "t2"}]

            def start(self):
                _t.sleep(0.6)
                return True

            def close(self):
                pass

        slock = _th.RLock()                                  # stands in for Session.lock

        def notify(text, level="info"):
            with slock:
                pass
        cat = {n: dl_mcp.Entry(n, {"command": "/bin/true"}) for n in ("a", "b")}
        with mock.patch.object(dl_mcp, "McpServer", FakeSrv):
            reg = dl_mcp.McpRegistry(surface="code", notify=notify,
                                     catalog=(cat, {**dl_mcp.SETTINGS, "max_tools": 2}, []))
            reg.enable("a")
            reg.turn += 1                                    # b in a later turn: the limit turns a off
            turn = _th.Thread(target=lambda: reg.enable("b", "x"), daemon=True)

            def client():
                _t.sleep(0.2)
                with slock:
                    reg.status()
            other = _th.Thread(target=client, daemon=True)
            turn.start()
            other.start()
            turn.join(5)
            other.join(5)
        self.assertFalse(turn.is_alive() or other.is_alive(), "deadlock between the registry and session locks")
        self.assertEqual(list(reg.enabled), ["b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
