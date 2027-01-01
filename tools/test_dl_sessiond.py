"""tools/test_dl_sessiond.py - the shared session daemon without a model: two clients see one session, slash commands,
shell commands behind the approval gate (answered from the other client), and a session that survives a restart.

    python tools/test_dl_sessiond.py
"""
from __future__ import annotations

import os as _os
_os.environ.setdefault("RAY_MEMORY_DIR", "off")   # the shared memory store stays out of these tests

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def private_run_dir(test: unittest.TestCase) -> None:
    """Point dl_sessiond.RUN_DIR at a temp folder for one test.  Each turn a test runs writes a running marker; in the
    real ~/.local/state/dl-ai/running/ the live daemon would take it for a cut-off turn and resume it at its next
    start (Registry.resume_cut_turns)."""
    sys.path.insert(0, str(HERE))
    import dl_sessiond
    from unittest import mock
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    patch = mock.patch.object(dl_sessiond, "RUN_DIR", Path(tmp.name) / "running")
    patch.start()
    test.addCleanup(patch.stop)


class Client:
    def __init__(self, path: Path, attach: bool = True):
        self.s = socket.socket(socket.AF_UNIX)
        self.s.settimeout(20)
        self.s.connect(str(path))
        self.f = self.s.makefile("rwb")
        if attach:
            self.send(op="attach")
            self.hello = self.next()

    def send(self, **msg):
        self.f.write((json.dumps({"session": "t", **msg}) + "\n").encode())
        self.f.flush()

    def next(self) -> dict:
        line = self.f.readline()
        if not line:
            raise EOFError
        return json.loads(line)

    def until(self, pred, limit=200) -> list[dict]:
        seen = []
        for _ in range(limit):
            ev = self.next()
            seen.append(ev)
            if pred(ev):
                return seen
        raise AssertionError(f"not seen in {seen[-5:]}")

    def close(self):
        self.s.close()


class SharedSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ws = root / "ws"
        self.ws.mkdir()
        self.env = {**os.environ, "HOME": str(root / "home"), "XDG_RUNTIME_DIR": str(root / "run"),
                    "STRATA_URL": "http://127.0.0.1:9", "STRATA_API_KEY": "x"}
        self.sock = root / "run" / "dl-ai" / "sessiond.sock"
        self.start()

    def start(self):
        self.proc = subprocess.Popen([sys.executable, str(HERE / "dl_sessiond.py"), "--workspace", str(self.ws)],
                                     env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                Client(self.sock, attach=False).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail(self.proc.stdout.read().decode())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def test_two_clients_one_session(self):
        a, b = Client(self.sock), Client(self.sock)
        self.assertEqual(a.hello["state"]["workspace"], str(self.ws))
        a.send(op="input", text="/think low")
        for c in (a, b):                                       # both see the command and its result
            seen = c.until(lambda e: e["type"] == "turn_end")
            self.assertIn({"user": "/think low"}, [{"user": e.get("text")} for e in seen if e["type"] == "user"])
            self.assertTrue(any(e["type"] == "notice" and "low" in e["text"] for e in seen))
        a.send(op="input", text="!echo hello-from-shell")
        seen = b.until(lambda e: e["type"] == "turn_end")
        self.assertTrue(any(e["type"] == "output" and "hello-from-shell" in e["text"] for e in seen))

    def test_destructive_shell_waits_for_approval(self):
        a, b = Client(self.sock), Client(self.sock)
        victim = self.ws / "victim"
        victim.mkdir()
        a.send(op="input", text=f"!rm -rf {victim}")
        req = b.until(lambda e: e["type"] == "approval_request")[-1]
        self.assertIn("deletes", req["reason"])
        self.assertTrue(victim.exists())
        side = Client(self.sock, attach=False)                 # a one-shot connection, as the web bridge sends
        side.send(op="deny", id=req["id"])
        self.assertEqual(side.next()["type"], "ok")
        seen = a.until(lambda e: e["type"] == "turn_end")
        self.assertTrue(any(e["type"] == "approval_resolved" and not e["ok"] for e in seen))
        self.assertTrue(victim.exists())
        a.send(op="input", text=f"!rm -rf {victim}")
        req = a.until(lambda e: e["type"] == "approval_request")[-1]
        a.send(op="approve", id=req["id"])
        a.until(lambda e: e["type"] == "turn_end")
        self.assertFalse(victim.exists())

    def test_session_survives_restart_and_exports(self):
        a = Client(self.sock)
        a.send(op="input", text="/cd sub")
        a.until(lambda e: e["type"] == "turn_end")
        a.close()
        self.stop()
        self.start()
        b = Client(self.sock)
        self.assertEqual(b.hello["state"]["workspace"], str(self.ws / "sub"))
        self.assertTrue(any(e["type"] == "user" and e["text"] == "/cd sub" for e in b.hello["events"]))
        c = Client(self.sock, attach=False)
        c.send(op="export")
        exp = c.next()
        self.assertTrue(exp["filename"].startswith("dl-ai-code-chat-") and exp["filename"].endswith(".md"))

    def test_busy_and_unknown(self):
        a = Client(self.sock)
        a.send(op="input", text="/nope")
        seen = a.until(lambda e: e["type"] == "turn_end")
        self.assertTrue(any(e["type"] == "notice" and "Unknown command" in e["text"] for e in seen))
        side = Client(self.sock, attach=False)
        side.send(op="approve", id="missing")
        self.assertEqual(side.next()["type"], "error")



class JobApprovalAfterInterrupt(unittest.TestCase):
    """A scheduled job's card must not be denied by an interrupt left over from the user's last turn."""

    def test_own_cancel_event(self):
        import threading
        sys.path.insert(0, str(HERE))
        import dl_sessiond as sessiond
        sess = sessiond.Session("audit-approve", Path(tempfile.mkdtemp()))
        try:
            sess.cancel.set()                                  # the user's last turn was interrupted
            job_cancel = threading.Event()
            got = []
            t = threading.Thread(target=lambda: got.append(sess.approve("tool", "x", "y", cancel=job_cancel)))
            t.start()
            for _ in range(50):
                if sess.pending:
                    break
                time.sleep(0.02)
            self.assertTrue(sess.pending)                      # still waiting, not denied at once
            sess.answer(next(iter(sess.pending)), True)
            t.join(5)
            self.assertEqual(got, [True])
        finally:
            sess.mcp.close()


class ScheduleStop(unittest.TestCase):
    def test_stop_the_running_job(self):
        import threading
        sys.path.insert(0, str(HERE))
        import dl_sessiond as sessiond
        self.assertIn("No scheduled job is running", sessiond.schedule_command("stop", Path(tempfile.mkdtemp())))
        fake = type("S", (), {"cancel": threading.Event()})()
        sessiond.RUNNING.update(job=9, session=fake)
        try:
            self.assertIn("Stopping job #9", sessiond.schedule_command("stop", Path(tempfile.mkdtemp())))
            self.assertTrue(fake.cancel.is_set())
        finally:
            sessiond.RUNNING.clear()


class DamagedSessionFile(unittest.TestCase):
    def test_seq_continues_after_the_highest_shown(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond as sessiond
        from unittest import mock
        d = Path(tempfile.mkdtemp())
        (d / "x.json").write_text(json.dumps({"seq": "bad", "events": [{"type": "text", "seq": 40}, {"seq": 41}],
                                              "messages": []}))
        with mock.patch.object(sessiond, "STATE_DIR", d):
            s = sessiond.Session.load("x", d)
        self.assertEqual(s.seq, 41)
        s.mcp.close()
        (d / "z.json").write_text(json.dumps({"messages": [
            {"role": "system", "content": "old"}, {"role": "user"}, {"role": "user", "content": "hi"},
            {"role": "assistant", "tool_calls": [{"id": "1"}]}, {"role": "weird", "content": "x"}]}))
        with mock.patch.object(sessiond, "STATE_DIR", d):
            z = sessiond.Session.load("z", d)
        self.assertEqual([m["role"] for m in z.messages], ["system", "user", "assistant"])
        self.assertEqual(z.messages[1]["content"], "hi")
        z.mcp.close()
        (d / "y.json").write_text("null")
        with mock.patch.object(sessiond, "STATE_DIR", d):
            sessiond.Session.load("y", d).mcp.close()
        self.assertTrue(list(d.glob("y.json.unreadable-*")))      # the damaged file is kept


class TurnEffort(unittest.TestCase):
    """A prompt sent with its own effort (the web app's spoken prompts: none) runs that turn at it; the session's
    /effort level is left as it was, and a prompt without one uses that level."""

    def setUp(self):
        private_run_dir(self)

    def test_a_turn_effort_wins_once(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        seen = []
        orig = dl_sessiond.cli.execute_agent_loop
        dl_sessiond.cli.execute_agent_loop = lambda **kw: (seen.append(kw["session_context"]["effort"]),
                                                           kw["workspace"])[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                s = dl_sessiond.Session("t", Path(tmp))
                s.save = lambda: None
                s.effort = "high"
                for effort in ("none", None):
                    s.submit("hello", effort=effort)
                    for _ in range(200):
                        if not s.busy:
                            break
                        time.sleep(0.01)
        finally:
            dl_sessiond.cli.execute_agent_loop = orig
        self.assertEqual(seen, ["none", "high"])
        self.assertEqual(s.effort, "high")

    def test_auto_effort_resolves_per_turn_and_explicit_turn_effort_still_wins(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        seen = []
        orig = dl_sessiond.cli.execute_agent_loop
        dl_sessiond.cli.execute_agent_loop = lambda **kw: (
            seen.append((
                kw["session_context"]["effort"],
                kw["session_context"].get("effort_auto"),
                kw["session_context"].get("reasoning_budget_tokens"),
            )),
            kw["workspace"],
        )[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                s = dl_sessiond.Session("t", Path(tmp))
                s.save = lambda: None
                s._command("/effort auto")
                self.assertEqual(s.effort, "auto")
                for prompt, turn_eff in [
                    ("hello Ray", None),
                    ("what's 15% of 80?", None),
                    ("explain what ROCm is", None),
                    ("fix the failing test in tools/x", None),
                    ("fix the failing test in tools/x", "none"),  # explicit per-turn override (e.g. voice_no_thinking)
                ]:
                    s.submit(prompt, effort=turn_eff)
                    for _ in range(200):
                        if not s.busy:
                            break
                        time.sleep(0.01)
                self.assertEqual(s.last_auto, ("high", "coding task"))
                notices = []
                s.notice = lambda text, level="info": notices.append(text)
                s._command("/effort show")
                self.assertEqual(notices, ["Thinking level: auto (chosen for each prompt). Last one: high, because the prompt asks for coding work."])
        finally:
            dl_sessiond.cli.execute_agent_loop = orig
        self.assertEqual(
            seen,
            [
                ("none", True, 0),
                ("low", True, 1024),
                ("medium", True, 2048),
                ("high", True, 4096),
                ("none", False, 0),
            ],
        )
        self.assertEqual(s.effort, "auto")

    def test_effort_auto_survives_save_and_load(self):
        from unittest import mock
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with mock.patch.object(dl_sessiond, "STATE_DIR", d):
                s = dl_sessiond.Session("save_test", d)
                s._command("/effort auto")
                s.save()
                loaded = dl_sessiond.Session.load("save_test", d)
                self.assertEqual(loaded.effort, "auto")
                loaded.mcp.close()
                s.mcp.close()

    def test_effort_auto_is_default_and_default_command_sets_it(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            s = dl_sessiond.Session("default_test", Path(tmp))
            self.assertEqual(s.effort, "auto")
            s._command("/effort high")
            self.assertEqual(s.effort, "high")
            s._command("/effort default")
            self.assertEqual(s.effort, "auto")
            s.mcp.close()

    def test_effort_bogus_warns(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            s = dl_sessiond.Session("t", Path(tmp))
            s.save = lambda: None
            notices = []
            s.notice = lambda text, level="info": notices.append((text, level))
            s._command("/effort bogus")
            self.assertTrue(any("Usage: /effort" in n[0] and n[1] == "warn" for n in notices))
            self.assertEqual(s.effort, "auto")
            s.mcp.close()

    def test_a_spoken_turn_gets_the_voice_note(self):
        """voice: true (the web Code tab's microphone) adds the spoken-answer note to that prompt only."""
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        seen = []
        orig = dl_sessiond.cli.execute_agent_loop
        dl_sessiond.cli.execute_agent_loop = lambda **kw: (seen.append(kw["messages"][-1]["content"]),
                                                           kw["workspace"])[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                s = dl_sessiond.Session("t", Path(tmp))
                s.save = lambda: None
                # the page in the Ray app has an origin of its own; "ray-android" is the app's voice drawer, which shows plain text
                for voice, origin in ((True, ""), (False, ""), (True, "ray-android"), (True, "ray-android-app-7")):
                    s.submit("hello Ray", origin=origin, voice=voice)
                    for _ in range(200):
                        if not s.busy:
                            break
                        time.sleep(0.01)
        finally:
            dl_sessiond.cli.execute_agent_loop = orig
        self.assertIn(dl_sessiond.cli.VOICE_NOTE, seen[0])
        self.assertNotIn("Spoken prompt", seen[1])
        self.assertIn("Nothing is drawn where this answer is shown", seen[2])
        self.assertIn(dl_sessiond.cli.VOICE_NOTE, seen[3])

    def test_ray_speaks_only_english(self):
        """Asked in German to speak German, Ray had DeepL translate his reply, which an English voice then read
        (2026-12-30)."""
        sys.path.insert(0, str(HERE))
        import dl_cli
        for thinking in (True, False):
            self.assertIn("Speak only English", dl_cli.voice_note(thinking))
        self.assertIn("you speak only English", dl_cli.about_text("Any model"))
        self.assertIn("without a word about the language", dl_cli.about_text("Any model"))      # he said it every time
        prompt = dl_cli.build_dl_system_prompt(Path("/nonexistent"))
        self.assertIn("you speak only English", prompt)
        self.assertNotIn("unless the user asks for another language", prompt)

    def test_preamble_only_when_the_model_thinks(self):
        """"hello Ray" is small talk (thinking off): no preamble sentence, which made the model answer only that it
        needed no tool.  A spoken question that thinks gets it."""
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        seen = []
        orig = dl_sessiond.cli.execute_agent_loop
        dl_sessiond.cli.execute_agent_loop = lambda **kw: (seen.append((kw["session_context"]["effort"],
                                                                         kw["messages"][-1]["content"])), kw["workspace"])[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                s = dl_sessiond.Session("t", Path(tmp))
                s.save = lambda: None
                s.effort = "auto"
                for prompt in ("hello Ray", "how warm is it in Zagreb right now and should I take a jacket"):
                    s.submit(prompt, voice=True)
                    for _ in range(200):
                        if not s.busy:
                            break
                        time.sleep(0.01)
        finally:
            dl_sessiond.cli.execute_agent_loop = orig
        preamble = dl_sessiond.cli.VOICE_PREAMBLE.strip()
        self.assertEqual(seen[0][0], "none")
        self.assertNotIn(preamble, seen[0][1])
        self.assertNotEqual(seen[1][0], "none")
        self.assertIn(preamble, seen[1][1])


class SavedSessions(unittest.TestCase):
    """/clear and /new keep the conversation they end; /sessions lists and searches, /resume brings one back (the
    one it replaces is kept first), /rename and /delete change the list. No model: the turns are written directly."""

    def setUp(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        from unittest import mock
        self.sd = dl_sessiond
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.patches = [mock.patch.object(dl_sessiond, "STATE_DIR", self.tmp / "sessions"),
                        mock.patch.object(dl_sessiond, "ARCHIVE_DIR", self.tmp / "archive")]
        for p in self.patches:
            p.start()
        self.s = dl_sessiond.Session("t", self.ws)
        self.seen = []
        self.q = __import__("queue").Queue()
        self.s.clients.add(self.q)

    def tearDown(self):
        self.s.mcp.close()
        for p in self.patches:
            p.stop()

    def turn(self, prompt, answer):
        self.s.emit({"type": "user", "text": prompt, "origin": "x"})
        self.s.emit({"type": "text", "text": answer})
        self.s.messages += [{"role": "user", "content": prompt}, {"role": "assistant", "content": answer}]

    def cmd(self, text):
        self.s.emit({"type": "user", "text": text, "origin": "x"})
        self.s._command(text)
        out = []
        while not self.q.empty():
            out.append(self.q.get())
        return out

    def notices(self, evs):
        return " ".join(e.get("text", "") for e in evs if e["type"] in ("notice", "output"))

    def test_clear_saves_and_resume_brings_it_back(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.")
        evs = self.cmd("/clear")
        self.assertIn("Fix the parser", self.notices(evs))
        self.assertEqual([m["role"] for m in self.s.messages], ["system"])
        items = self.sd.archive_list("t")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Fix the parser in tools/x.py")
        self.assertEqual(items[0]["turns"], 1)
        data = self.sd.archive_read("t", items[0]["id"])
        self.assertFalse(any(e.get("text") == "/clear" for e in data["events"]))   # not the command that saved it
        self.assertEqual(self.cmd("/clear")[-1]["type"], "state")                 # an empty conversation is not kept
        self.assertEqual(len(self.sd.archive_list("t")), 1)

        self.turn("Second task: write the docs", "Docs written.")
        evs = self.cmd("/resume 1")
        restored = [e for e in evs if e["type"] == "restored"]
        self.assertEqual(len(restored), 1)
        self.assertTrue(any(e.get("text") == "Done, the parser is fixed." for e in restored[0]["events"]))
        self.assertEqual(self.s.messages[1]["content"], "Fix the parser in tools/x.py")
        self.assertEqual(self.s.messages[0]["role"], "system")
        titles = [m["title"] for m in self.sd.archive_list("t")]
        self.assertEqual(titles, ["Second task: write the docs"])                 # the live one left the list
        # cleared again, it goes back under its old id (not a second copy)
        old_id = self.s.archive_id
        self.cmd("/new")
        self.assertIn(old_id, [m["id"] for m in self.sd.archive_list("t")])
        self.assertEqual(len(self.sd.archive_list("t")), 2)

    def test_search_rename_delete(self):
        self.turn("Plan the garden lights", "Use the group light.garden.")
        self.cmd("/new")
        self.turn("Benchmark the engine", "4K prompt 302 tok/s.")
        self.cmd("/new")
        self.assertEqual([m["n"] for m in self.sd.archive_list("t")], [1, 2])
        found = self.sd.archive_list("t", "302 tok")
        self.assertEqual([m["title"] for m in found], ["Benchmark the engine"])
        self.assertIn("302 tok/s", found[0]["snippet"])
        self.assertEqual(found[0]["n"], 1)                                        # the number of the full list
        self.assertIn("garden", self.notices(self.cmd("/sessions garden")))
        self.cmd("/rename 2 Garden lighting")
        self.assertEqual(self.sd.archive_list("t")[1]["title"], "Garden lighting")
        self.cmd("/rename My live task")
        self.assertEqual(self.s.state()["title"], "My live task")
        self.assertIn("Deleted", self.notices(self.cmd("/delete 1")))
        self.assertEqual([m["title"] for m in self.sd.archive_list("t")], ["Garden lighting"])
        self.assertTrue(list((self.tmp / "archive" / "t" / ".deleted").glob("*.json")))   # recoverable
        self.assertIn("No saved conversation", self.notices(self.cmd("/resume 9")))
        (self.tmp / "archive" / "t" / "index.json").write_text("{broken")
        self.assertEqual([m["title"] for m in self.sd.archive_list("t")], ["Garden lighting"])  # rebuilt from files

    def test_saved_fields_survive_a_restart(self):
        self.turn("Keep me", "ok")
        self.cmd("/new")
        self.cmd("/resume 1")
        self.cmd("/rename Kept")
        self.s.save()
        again = self.sd.Session.load("t", self.ws)
        self.assertEqual((again.archive_id, again.title), (self.s.archive_id, "Kept"))
        again.mcp.close()


class RewindEditBranch(SavedSessions):
    """/rewind N, /edit N <text> and /branch N [text] go back to just before a prompt: its event and its user
    message (found by the dl_turn mark) and everything after them leave the conversation."""

    def turn(self, prompt, answer):
        self.s.emit({"type": "user", "text": prompt, "origin": "me"})
        self.s.messages += [{"role": "user", "content": prompt, "dl_turn": self.s.seq},
                            {"role": "assistant", "content": answer}]
        self.s.emit({"type": "text", "text": answer})

    def three(self):
        self.turn("first prompt", "first answer")
        self.turn("second prompt", "second answer")
        self.turn("third prompt", "third answer")

    def test_prompts_and_rewind(self):
        self.three()
        self.assertIn("2. second prompt", self.notices(self.cmd("/prompts")))
        self.s._turn_origin = "me"
        evs = self.cmd("/rewind 2")
        self.assertEqual([m.get("content") for m in self.s.messages[1:]], ["first prompt", "first answer"])
        self.assertEqual([e.get("text") for e in self.s.events if e["type"] in ("user", "text")],
                         ["first prompt", "first answer"])
        restored = [e for e in evs if e["type"] == "restored"]
        self.assertEqual(len(restored), 1)
        self.assertEqual([e for e in evs if e["type"] == "rewound"][0]["text"], "second prompt")
        self.assertEqual(self.s.messages[0]["role"], "system")

    def frozen_start(self):
        import dl_prompt as P
        core = [{"type": "function", "function": {"name": "run_command", "description": "d", "parameters": {}}}]
        music = {"type": "function", "function": {"name": "pc_music__play", "description": "d", "parameters": {}}}
        self.s.messages[0] = {"role": "system", "content": "frozen", P.FROZEN_MARK: True, P.TOOLS_HEAD: core,
                              P.TOOLS_LATE: {}}
        self.turn("first prompt", "first answer")
        self.turn("second prompt", "second answer")
        self.s.messages[-2]["content"] += P.new_tools_note([music])
        self.s.messages[0][P.TOOLS_LATE] = {"pc_music__play": [P._tool_hash(music), music]}
        self.turn("third prompt", "third answer")
        return P, core

    def test_rewind_keeps_a_frozen_start_and_its_header(self):
        """The conversation's start stays what the engine saved; a tool whose note was cut is no longer declared
        (Antigravity audit 2026-12-07: the system prompt was rebuilt, so the kept part was read again)."""
        P, core = self.frozen_start()
        self.s._turn_origin = "me"
        self.cmd("/rewind 3")
        head = self.s.messages[0]
        self.assertEqual((head["content"], head[P.TOOLS_HEAD]), ("frozen", core))
        self.assertIn("pc_music__play", head[P.TOOLS_LATE])          # its note is in the kept second prompt
        self.cmd("/rewind 2")
        self.assertEqual(self.s.messages[0]["content"], "frozen")
        self.assertEqual(self.s.messages[0][P.TOOLS_LATE], {})       # its note was cut

    def test_rewind_past_a_memory_note_builds_the_system_prompt_again(self):
        P, _core = self.frozen_start()
        self.s.messages[-2]["content"] += "\n\n<memory_update>\nchanged\n</memory_update>"
        self.s._turn_origin = "me"
        self.cmd("/rewind 3")
        self.assertNotIn(P.FROZEN_MARK, self.s.messages[0])
        self.assertNotIn(P.TOOLS_HEAD, self.s.messages[0])

    def test_edit_returns_the_new_prompt_as_its_own_turn(self):
        self.three()
        self.s.emit({"type": "user", "text": "/edit 3 a better third", "origin": "me"})
        self.s._turn_origin = "me"
        prompt = self.s._command("/edit 3 a better third")
        self.assertEqual(prompt, "a better third")
        users = [e for e in self.s.events if e["type"] == "user"]
        self.assertEqual([e["text"] for e in users], ["first prompt", "second prompt", "a better third"])
        self.assertEqual(self.s._turn_seq, users[-1]["seq"])                     # the agent marks its message
        self.assertEqual(len(self.s.messages), 5)                                 # system + two turns
        self.assertIn("Usage", self.notices(self.cmd("/edit 2")))

    def test_branch_keeps_the_whole_conversation(self):
        self.three()
        self.cmd("/rename Big task")
        self.cmd("/branch 2")
        saved = self.sd.archive_list("t")
        self.assertEqual([(m["title"], m["turns"]) for m in saved], [("Big task", 3)])
        self.assertEqual([m.get("content") for m in self.s.messages[1:]], ["first prompt", "first answer"])
        self.assertIsNone(self.s.archive_id)
        self.assertEqual(self.s.title, "Big task (branch)")
        self.cmd("/new")                                                           # the branch is saved apart
        self.assertEqual(sorted(m["title"] for m in self.sd.archive_list("t")), ["Big task", "Big task (branch)"])

    def test_web_ref_unmarked_prompt_and_trimmed_prompt(self):
        self.three()
        second = [e for e in self.s.events if e.get("text") == "second prompt"][0]
        for m in self.s.messages:                                                  # a session from before the marks
            m.pop("dl_turn", None)
        self.cmd(f"/rewind @{second['seq']}")
        self.assertEqual(len(self.s.messages), 3)
        self.turn("again", "ok")
        self.s.messages = [m for m in self.s.messages if m.get("content") != "again"]   # trimmed away
        evs = self.cmd("/rewind 2")
        self.assertIn("no longer in the model's context", self.notices(evs))
        self.assertEqual(len(self.prompts_now()), 2)                               # nothing was cut
        self.assertIn("N from 1 to 2", self.notices(self.cmd("/rewind 7")))

    def test_unmarked_prompt_inside_a_built_message(self):
        """2026-10-27: a prompt sent before the marks is stored as "[Now: ...]\\n<prompt>" (with_now), or as parts."""
        self.s.emit({"type": "user", "text": "how are you?", "origin": "me"})
        self.s.messages += [{"role": "user", "content": "[Now: utorak, 27.10.2026. 17:44 (Europe/Zagreb)]\nhow are you?"},
                            {"role": "assistant", "content": "fine"}]
        self.s.emit({"type": "user", "text": "look at this\n@shot.png", "origin": "me"})
        self.s.messages += [{"role": "user", "content": [{"type": "text", "text": "[Now: x]\nlook at this\n(image)"},
                                                         {"type": "image_url", "image_url": {"url": "data:"}}]},
                            {"role": "assistant", "content": "a cat"}]
        self.cmd("/rewind 2")
        self.assertEqual(len(self.s.messages), 3)
        self.cmd("/branch 1")
        self.assertEqual([m["role"] for m in self.s.messages], ["system"])
        self.assertEqual(self.sd.archive_list("t")[0]["turns"], 1)

    def prompts_now(self):
        return self.s.prompt_events()

    def test_the_mark_is_not_sent_to_the_model(self):
        import dl_cli
        from unittest import mock
        sent = {}

        def fake(req, *a, **k):
            sent.update(json.loads(req.data))
            raise OSError("stop here")
        with mock.patch.object(dl_cli.urllib.request, "urlopen", fake):
            try:
                dl_cli.stream_chat_turn(
                    [{"role": "user", "content": "hi", "dl_turn": 5, "dl_handoff": 1, "dl_handoff_seq": 3}],
                    "http://127.0.0.1:9", "x")
            except Exception:
                pass
        self.assertEqual(sent.get("messages"), [{"role": "user", "content": "hi"}])

    def test_post_handoff_rewind_edit_branch_and_help(self):
        from unittest import mock
        self.assertIn("/handoff", self.notices(self.cmd("/help")))
        self.three()
        with mock.patch.object(self.sd.cli, "generate_handoff_diary",
                               return_value="### Objective & Acceptance Criteria\n- Test"):
            self.cmd("/handoff")
        self.assertEqual(self.s.state().get("handoff"), 1)
        saved_before = len(self.sd.archive_list("t"))
        for bad in ("/rewind 1", "/edit 2 retry", "/branch 3"):
            evs = self.cmd(bad)
            self.assertIn("before session handoff #1", self.notices(evs))
            self.assertIn("use /sessions and /resume", self.notices(evs))
        self.assertEqual(len(self.sd.archive_list("t")), saved_before)  # failed /branch did not add a duplicate snapshot
        self.turn("fourth prompt", "fourth answer")
        self.turn("fifth prompt", "fifth answer")
        evs = self.cmd("/rewind 5")
        self.assertEqual([e["text"] for e in evs if e["type"] == "rewound"], ["fifth prompt"])
        self.assertEqual(self.sd.cli._prior_handoff(self.s.messages)[0], 1)
        self.assertEqual(self.s.messages[-2]["content"], "fourth prompt")
        self.assertEqual(self.s.messages[-1]["content"], "fourth answer")


class TurnOrigin(unittest.TestCase):
    """A normal turn routes with the client's origin, so a server tied to it (the phone's) turns on; only queued turns
    did before (Antigravity audit 2026-12-07)."""

    def setUp(self):
        private_run_dir(self)

    def test_a_normal_turn_routes_with_its_origin(self):
        from unittest import mock
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            s = dl_sessiond.Session("o1", Path(tmp))
            s.save = lambda: None
            seen = []

            def route(text, origin="", mode=None):
                seen.append(origin)
                return []
            done = {"content": "Hi.", "reasoning": "", "tokens": 2, "prompt_tokens": 10, "finish_reason": "stop",
                    "tool_calls": []}
            with mock.patch.object(type(s.mcp), "active", new_callable=mock.PropertyMock, return_value=True), \
                    mock.patch.object(s.mcp, "route", side_effect=route), \
                    mock.patch.object(dl_sessiond.cli, "chat_turn_in_context", return_value=done), \
                    mock.patch.dict(os.environ, {"DL_REVIEW": "0", "DL_BROWSER_CHECK": "0"}):
                s.submit("what's my battery at?", origin="ray-android-app-1a2b")
                for _ in range(300):
                    if not s.busy:
                        break
                    time.sleep(0.01)
            s.mcp.close()
            self.assertEqual(seen[:1], ["ray-android-app-1a2b"])


class QueuedInput(unittest.TestCase):
    """Input sent while Ray is working is queued instead of rejected, shown in state.queued, removable/editable, and
    picked up at the next tool-round boundary, before finish checks, or when the current turn ends."""

    def setUp(self):
        private_run_dir(self)

    def test_mid_loop_pickup_between_tool_rounds_and_rewind(self):
        import threading
        from unittest import mock
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "a.txt").write_text("alpha\n", encoding="utf-8")
            s = dl_sessiond.Session("q1", ws)
            s.save = lambda: None
            seen_states = []
            q = __import__("queue").Queue()
            s.clients.add(q)
            tool_started = threading.Event()
            allow_tool_finish = threading.Event()
            rounds = []

            def fake_turn(messages, *a, **kw):
                rounds.append([m["role"] for m in messages])
                if len(rounds) == 1:
                    return {"content": "", "reasoning": "", "tokens": 5, "prompt_tokens": 20, "finish_reason": "tool_calls",
                            "tool_calls": [{"id": "c1", "function": {"name": "view_file",
                                                                     "arguments": json.dumps({"AbsolutePath": "a.txt"})}}]}
                return {"content": "Both done.", "reasoning": "", "tokens": 5, "prompt_tokens": 30,
                        "finish_reason": "stop", "tool_calls": []}

            orig_dispatch = dl_sessiond.cli.dispatch_dl_tool

            def slow_dispatch(fn_name, args, *a, **kw):
                tool_started.set()
                allow_tool_finish.wait(5)
                return orig_dispatch(fn_name, args, *a, **kw)

            with mock.patch.object(dl_sessiond.cli, "chat_turn_in_context", fake_turn), \
                 mock.patch.object(dl_sessiond.cli, "dispatch_dl_tool", slow_dispatch), \
                 mock.patch.dict(os.environ, {"DL_REVIEW": "0", "DL_BROWSER_CHECK": "0"}):
                r1 = s.submit("read a.txt", origin="web")
                self.assertEqual(r1, {"queued": False})
                self.assertTrue(tool_started.wait(5))
                # While the tool is running, user sends a second prompt and a /yolo toggle
                r_yolo = s.submit("/yolo", origin="web")
                r2 = s.submit("also check dark mode", origin="web")
                self.assertTrue(r_yolo["queued"])
                self.assertTrue(r2["queued"])
                self.assertEqual([item["text"] for item in s.state()["queued"]], ["/yolo", "also check dark mode"])
                allow_tool_finish.set()
                for _ in range(200):
                    if not s.busy:
                        break
                    time.sleep(0.01)
                self.assertFalse(s.busy)

            while not q.empty():
                ev = q.get()
                if ev["type"] == "state":
                    seen_states.append(ev["queued"])
                self.assertFalse(ev["type"] == "notice" and "The session is working" in ev.get("text", ""))
            # Queue had the items while busy, then emptied when picked up
            self.assertTrue(any(len(st) == 2 for st in seen_states))
            self.assertEqual(s.state()["queued"], [])
            self.assertTrue(s.yolo)
            # Round 2 saw the tool result AND the queued user message right after it
            self.assertEqual(rounds, [["system", "user"], ["system", "user", "assistant", "tool", "user"]])
            # The picked-up prompt carries dl_turn so /prompts and /rewind work on it
            self.assertEqual([e["text"] for e in s.prompt_events()], ["read a.txt", "also check dark mode"])
            s. _command("/rewind 2")
            self.assertEqual([e["text"] for e in s.prompt_events()], ["read a.txt"])
            s.mcp.close()

    def test_pickup_before_finish_checks_when_no_tool_calls(self):
        import threading
        from unittest import mock
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            s = dl_sessiond.Session("q2", ws)
            s.save = lambda: None
            in_turn = threading.Event()
            release_turn = threading.Event()
            calls = []

            def fake_turn(messages, *a, **kw):
                calls.append(len(messages))
                if len(calls) == 1:
                    in_turn.set()
                    release_turn.wait(5)
                    return {"content": "First answer.", "reasoning": "", "tokens": 4, "prompt_tokens": 10,
                            "finish_reason": "stop", "tool_calls": []}
                return {"content": "Second answer.", "reasoning": "", "tokens": 4, "prompt_tokens": 20,
                        "finish_reason": "stop", "tool_calls": []}

            with mock.patch.object(dl_sessiond.cli, "chat_turn_in_context", fake_turn), \
                 mock.patch.dict(os.environ, {"DL_REVIEW": "0", "DL_BROWSER_CHECK": "0"}):
                s.submit("first question")
                self.assertTrue(in_turn.wait(5))
                qres = s.submit("follow-up question")
                self.assertTrue(qres["queued"])
                release_turn.set()
                for _ in range(200):
                    if not s.busy:
                        break
                    time.sleep(0.01)
                self.assertFalse(s.busy)
            self.assertEqual(len(calls), 2)
            self.assertEqual([m["role"] for m in s.messages], ["system", "user", "assistant", "user", "assistant"])
            s.mcp.close()

    def test_queue_delete_and_end_of_turn_drain(self):
        import threading
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            s = dl_sessiond.Session("q3", ws)
            s.save = lambda: None
            hold = threading.Event()
            started = threading.Event()
            orig_cmd = s._command

            def slow_cmd(text):
                if text == "/status":
                    started.set()
                    hold.wait(5)
                    s.output("Strata engine", "ok")
                    return None
                return orig_cmd(text)

            s._command = slow_cmd
            s.submit("/status")
            self.assertTrue(started.wait(5))
            q1 = s.submit("draft one")
            q2 = s.submit("/plan")
            self.assertEqual(len(s.state()["queued"]), 2)
            # User clicks Edit/Remove on "draft one": queue_remove returns its text so the UI can restore it
            removed = s.queue_remove(q1["id"])
            self.assertEqual(removed["text"], "draft one")
            self.assertEqual([x["id"] for x in s.state()["queued"]], [q2["id"]])
            # /queue while busy works immediately without queuing itself
            s.submit("/queue")
            self.assertEqual([x["id"] for x in s.state()["queued"]], [q2["id"]])
            hold.set()
            for _ in range(200):
                if not s.busy:
                    break
                time.sleep(0.01)
            self.assertFalse(s.busy)
            self.assertEqual(s.mode, "plan")
            self.assertEqual(s.state()["queued"], [])
            s.mcp.close()

    def test_state_event_mid_stream_keeps_open_block_merged(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        with tempfile.TemporaryDirectory() as tmp:
            s = dl_sessiond.Session("q4", Path(tmp))
            s.emit({"type": "text", "text": "Hello "})
            s.emit_state()
            s.emit({"type": "text", "text": "world!"})
            texts = [e for e in s.events if e["type"] == "text"]
            self.assertEqual(len(texts), 1)
            self.assertEqual(texts[0]["text"], "Hello world!")
            s.mcp.close()


class ResumeAfterKill(unittest.TestCase):
    """A turn cut off by an out-of-memory kill is resumed once, automatically (2026-11-14)."""

    def setUp(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        from unittest import mock
        self.sd, self.mock = dl_sessiond, mock
        self.tmp = Path(tempfile.mkdtemp())
        for p in (mock.patch.object(dl_sessiond, "STATE_DIR", self.tmp / "sessions"),
                  mock.patch.object(dl_sessiond, "RUN_DIR", self.tmp / "running"),
                  mock.patch.object(dl_sessiond, "RESUME_DELAY_S", 0)):
            p.start()
            self.addCleanup(p.stop)

    def wait_idle(self, s, extra=0.0):
        time.sleep(extra)
        for _ in range(300):
            if not s.busy:
                return
            time.sleep(0.01)

    def test_marker_while_running_and_gone_after(self):
        seen = []
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop",
                                    lambda **kw: (seen.append((self.tmp / "running" / "t.json").exists()),
                                                  kw["workspace"])[1]):
            s.submit("fix it")
            self.wait_idle(s)
        self.assertEqual(seen, [True])
        self.assertFalse((self.tmp / "running" / "t.json").exists())

    def test_a_round_refreshes_the_marker_time(self):
        import json as _json
        ages = []
        marker = self.tmp / "running" / "t.json"

        def loop(**kw):
            info = _json.loads(marker.read_text())
            info["ts"] -= 9000                           # as if the turn had been running for 2.5 hours
            marker.write_text(_json.dumps(info))
            kw["session_context"]["on_round"]()
            ages.append(time.time() - _json.loads(marker.read_text())["ts"])
            return kw["workspace"]
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop", loop):
            s.submit("fix it")
            self.wait_idle(s)
        self.assertEqual(len(ages), 1)
        self.assertLess(ages[0], 60)
        self.assertFalse(marker.exists())

    def test_git_go_ahead_carries_over_follow_ups_only(self):
        seen = []
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop",
                                    lambda **kw: (seen.append(kw["session_context"]["git_ok"]), kw["workspace"])[1]):
            for text in ("commit the change", "yes, use git for that", "continue",
                         self.sd.RESUME_TEXT + "\n\nCut-off request: tidy up", "now fix the header"):
                s.submit(text)
                self.wait_idle(s)
        self.assertEqual(seen, [False, True, True, True, False])

    def test_task_words_carry_over_follow_ups_only(self):
        seen = []
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop",
                                    lambda **kw: (seen.append(kw["session_context"]["task_text"]), kw["workspace"])[1]):
            for text in ("take a photo with the camera", "continue", "now fix the header"):
                s.submit(text)
                self.wait_idle(s)
        self.assertEqual(seen[0], "take a photo with the camera")
        self.assertIn("camera", seen[1])
        self.assertEqual(seen[2], "now fix the header")

    def test_a_few_words_right_after_a_turn_keep_its_request_words(self):
        # live 2026-12-10: "play music", "on YouTube music", then "algorithm" was refused as a request of its own
        seen, git = [], []
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None

        def loop(**kw):
            seen.append(kw["session_context"]["task_text"])
            git.append(kw["session_context"]["git_ok"])
            return kw["workspace"]
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop", loop):
            for text in ("play music", "on YouTube music", "algorithm", "commit it with git", "the second"):
                s.submit(text)
                self.wait_idle(s)
        self.assertEqual(seen[0], "play music")
        self.assertIn("play music", seen[2])
        self.assertIn("algorithm", seen[2])
        self.assertEqual(git, [False, False, False, True, False])     # git's go-ahead is not carried by a few words
        self.assertEqual(seen[3], "commit it with git")               # a longer prompt is a request of its own

    def test_a_few_words_do_not_carry_after_a_pause_a_question_or_a_new_conversation(self):
        sd = self.sd
        self.assertTrue(sd.brief_follow_up("algorithm", 20))
        self.assertTrue(sd.brief_follow_up("the Muse one", 20))
        self.assertFalse(sd.brief_follow_up("algorithm", sd.FOLLOW_WORDS_S + 1))
        self.assertFalse(sd.brief_follow_up("algorithm", None))
        self.assertFalse(sd.brief_follow_up("what is that?", 20))
        self.assertFalse(sd.brief_follow_up("/mcp", 20))
        self.assertFalse(sd.brief_follow_up("please fix the header now", 20))
        seen = []
        s = sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(sd.cli, "execute_agent_loop",
                                    lambda **kw: (seen.append(kw["session_context"]["task_text"]), kw["workspace"])[1]):
            s.submit("take a photo with the camera")
            self.wait_idle(s)
            s.reset()
            s.submit("algorithm")
            self.wait_idle(s)
        self.assertEqual(seen[1], "algorithm")

    def test_an_empty_plan_gets_no_plan_card(self):
        # 2026-12-10 Qwen4 replay: the thinking ran to its budget, the answer was empty, and the card still asked
        # "Execute this plan?"
        for answer, card in (("", False), ("1. Run date.\n2. Write stackfall.html.", True)):
            events = []
            s = self.sd.Session("t", self.tmp)
            s.save = lambda: None
            s.emit = lambda e, events=events: events.append(e)

            def loop(answer=answer, s=s, **kw):
                s.messages.append({"role": "assistant", "content": answer})
                return kw["workspace"]
            with self.mock.patch.object(self.sd.cli, "execute_agent_loop", loop), \
                    self.mock.patch.dict("os.environ", {"DL_ADVISOR": "0"}):
                s.submit("/plan build the game")
                self.wait_idle(s)
            cards = [e for e in events if e.get("type") == "approval_request" and e.get("kind") == "plan"]
            self.assertEqual(bool(cards), card, answer)
            if not card:
                self.assertTrue(any("without a plan" in str(e.get("text")) for e in events if e.get("type") == "notice"))

    def test_engine_death_resumes_once(self):
        prompts = []

        def loop(**kw):
            prompts.append(kw["session_context"]["user_text"])
            raise RuntimeError("Strata stream error: the engine stopped unexpectedly (exit code -9)")
        s = self.sd.Session("t", self.tmp)
        s.save = lambda: None
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop", loop):
            s.submit("fix it")
            self.wait_idle(s, 0.2)
            self.wait_idle(s, 0.3)
        self.assertEqual(prompts, ["fix it", self.sd.RESUME_TEXT])     # the resumed turn failing is not resumed again
        self.assertTrue(any("fix it" in str(m.get("content", "")) for m in s.messages if m.get("role") == "user"))

    def test_mid_turn_save_and_cut_text_fallback(self):
        saves = []
        s = self.sd.Session("t2", self.tmp)
        orig_save = s.save
        s.save = lambda: (saves.append(len(s.messages)), orig_save())

        def loop(**kw):
            kw["session_context"]["on_round"]()
            return kw["workspace"]
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop", loop):
            s.submit("build tetris")
            self.wait_idle(s)
        self.assertGreaterEqual(len(saves), 3)                          # on user append, on tool round, and at turn end

        # If a daemon kill happened before the user message reached disk, the marker's text is carried into RESUME_TEXT
        (self.tmp / "running").mkdir(exist_ok=True)
        (self.tmp / "running" / "unsaved.json").write_text(json.dumps({
            "session": "unsaved", "ts": time.time(), "text": "fix the wall kicks", "resumed": False
        }))
        seen = []
        reg = self.sd.Registry(self.tmp)
        with self.mock.patch.object(self.sd.cli, "execute_agent_loop",
                                    lambda **kw: (seen.append(kw["session_context"]["user_text"]), kw["workspace"])[1]):
            self.assertEqual(reg.resume_cut_turns(), ["unsaved"])
            self.wait_idle(reg.get("unsaved"), 0.1)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith(self.sd.RESUME_TEXT))
        self.assertIn("Cut-off request: fix the wall kicks", seen[0])

    def test_daemon_start_resumes_a_cut_turn(self):
        (self.tmp / "running").mkdir()
        (self.tmp / "running" / "t.json").write_text(json.dumps({"session": "t", "ts": time.time(), "text": "x",
                                                                 "resumed": False}))
        (self.tmp / "running" / "old.json").write_text(json.dumps({"session": "old", "ts": time.time() - 99999}))
        (self.tmp / "running" / "again.json").write_text(json.dumps({"session": "again", "ts": time.time(),
                                                                     "resumed": True}))
        got = []
        reg = self.sd.Registry(self.tmp)
        with self.mock.patch.object(self.sd.Session, "resume_later", lambda self_, why: got.append(self_.name)):
            self.assertEqual(reg.resume_cut_turns(), ["t"])
        self.assertEqual(got, ["t"])
        self.assertEqual(list((self.tmp / "running").glob("*.json")), [])


class NewChatAfterIdle(unittest.TestCase):
    """A prompt that comes NEW_CHAT_IDLE_S after the last turn starts a new conversation, the old one saved as /clear
    saves it (the user's choice, 2026-12-05): not for commands or a "continue", not while an approved plan has open
    items, not within NEW_CHAT_ASKED_MAX_S while Ray waits for an answer.  No model: turns are written directly or
    answered by a stub."""

    def setUp(self):
        sys.path.insert(0, str(HERE))
        import dl_sessiond
        from unittest import mock
        self.sd, self.mock = dl_sessiond, mock
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.patches = [mock.patch.object(dl_sessiond, "STATE_DIR", self.tmp / "sessions"),
                        mock.patch.object(dl_sessiond, "ARCHIVE_DIR", self.tmp / "archive"),
                        mock.patch.object(dl_sessiond, "RUN_DIR", self.tmp / "running"),
                        mock.patch.object(dl_sessiond, "NEW_CHAT_IDLE_S", 600.0),
                        mock.patch.object(dl_sessiond, "NEW_CHAT_ASKED_MAX_S", 3600.0)]
        for p in self.patches:
            p.start()
        self.s = dl_sessiond.Session("t", self.ws)
        self.q = __import__("queue").Queue()
        self.s.clients.add(self.q)
        self.now = time.time()

    def tearDown(self):
        self.s.mcp.close()
        for p in self.patches:
            p.stop()

    def turn(self, prompt, answer, ago):
        self.s.emit({"type": "user", "text": prompt, "origin": "x"})
        self.s.emit({"type": "text", "text": answer})
        self.s.messages += [{"role": "user", "content": prompt}, {"role": "assistant", "content": answer}]
        self.s.last_used = self.now - ago

    def due(self, text="What is the weather in Zagreb?"):
        return self.s.new_chat_due(text, now=self.now)

    def events(self):
        out = []
        while not self.q.empty():
            out.append(self.q.get())
        return out

    def test_due_after_the_pause_only(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.", 660)
        self.assertAlmostEqual(self.due(), 660, delta=1)
        self.s.last_used = self.now - 540
        self.assertIsNone(self.due())
        self.s.last_used = None                              # no turn has ended yet
        self.assertIsNone(self.due())
        self.s.last_used = self.now - 660
        with self.mock.patch.object(self.sd, "NEW_CHAT_IDLE_S", 0.0):
            self.assertIsNone(self.due())

    def test_not_for_commands_continue_plan_start_or_resume(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.", 3 * 3600)
        for text in ("/sessions", "/resume 1", "!ls", "continue", "Go on", "proceed",
                     self.sd.RESUME_TEXT + "\n\nCut-off request: fix it", self.sd.EXECUTE_PLAN,
                     self.sd.EXECUTE_PLAN_FILE.format(plan="PLAN.md"), "   "):
            self.assertIsNone(self.due(text), text[:40])
        self.assertIsNotNone(self.due("Fix the CSS of the login page"))

    def test_not_for_an_empty_conversation(self):
        self.s.last_used = self.now - 3600
        self.assertIsNone(self.due())

    def test_not_while_an_approved_plan_has_open_items(self):
        self.turn("Plan the parser rewrite", "Here is the plan.", 2 * 3600)
        plan = self.ws / "PLAN.md"
        plan.write_text("# Parser\n\n## Progress\n- [x] read the old parser\n- [ ] write the new one\n")
        self.s.plan_file = str(plan)
        self.assertIsNone(self.due())
        plan.write_text("# Parser\n\n## Progress\n- [x] read the old parser\n- [x] write the new one\n")
        self.assertIsNotNone(self.due())

    def test_a_short_answer_to_rays_question_keeps_it_for_an_hour(self):
        self.turn("Fix the parser in tools/x.py", "Fixed. Want me to add a test for it? 🐾", 900)
        for text in ("yes", "Yeah, go ahead.", "no thanks", "um, do it"):
            self.assertIsNone(self.due(text), text)
        self.assertIsNotNone(self.due("What is the weather in Zagreb?"))   # a new request is not an answer
        self.s.last_used = self.now - 2 * 3600
        self.assertIsNotNone(self.due("yes"))
        self.s.messages[-1]["content"] = "Fixed."                  # no question asked: "yes" is not an answer
        self.s.last_used = self.now - 900
        self.assertIsNotNone(self.due("yes"))

    def test_hi_there_after_a_greeting_starts_a_new_one(self):
        # The user's report, 2026-12-05: "hi", then "hi there" 22 minutes later kept the conversation, because the
        # greeting's reply ended with a question.
        self.turn("hi", "Hey! Good to hear from you. What's on your mind today?", 22 * 60 + 35)
        self.assertAlmostEqual(self.due("hi there"), 22 * 60 + 35, delta=1)

    def test_an_open_plan_offer_keeps_it_for_an_hour(self):
        self.turn("Plan the parser rewrite", "Here is the plan.", 900)
        self.s.plan_offer = "abc123"                            # "Execute this plan?": any reply is about the plan
        self.assertIsNone(self.due("Change step 2 to use a dict instead of a list"))
        self.s.last_used = self.now - 2 * 3600
        self.assertIsNotNone(self.due("Change step 2 to use a dict instead of a list"))

    def test_the_new_conversation_saves_the_old_one_and_keeps_the_queue(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.", 840)
        self.s.queue.append({"id": "q1", "text": "and the docs", "origin": "x", "effort": None, "voice": False})
        self.events()
        self.s.new_chat_after_idle(840)
        evs = self.events()
        self.assertEqual([m["role"] for m in self.s.messages], ["system"])
        self.assertEqual([i["text"] for i in self.s.queue], ["and the docs"])
        items = self.sd.archive_list("t")
        self.assertEqual([i["title"] for i in items], ["Fix the parser in tools/x.py"])
        self.assertEqual([e["type"] for e in evs][:2], ["cleared", "notice"])
        self.assertEqual(evs[1]["text"], "New conversation: 14 minutes since the last turn. The last one is saved as "
                                         "\"Fix the parser in tools/x.py\": /resume 1 brings it back.")
        self.s.reset()                                      # /clear still drops what was queued
        self.assertEqual(self.s.queue, [])

    def test_submit_after_a_pause_runs_the_prompt_in_a_new_conversation(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.", 700)
        seen = []

        def fake_turn(messages, *a, **kw):
            seen.append([m["role"] for m in messages])
            return {"content": "It is sunny.", "reasoning": "", "tokens": 4, "prompt_tokens": 10,
                    "finish_reason": "stop", "tool_calls": []}

        self.events()
        start = time.time()
        with self.mock.patch.object(self.sd.cli, "chat_turn_in_context", fake_turn), \
             self.mock.patch.dict(os.environ, {"DL_REVIEW": "0", "DL_BROWSER_CHECK": "0"}):
            self.s.submit("What is the weather in Zagreb?")
            for _ in range(500):
                if not self.s.busy:
                    break
                time.sleep(0.01)
        self.assertFalse(self.s.busy)
        self.assertEqual(seen, [["system", "user"]])          # the old turns were not sent
        self.assertEqual([m["role"] for m in self.s.messages], ["system", "user", "assistant"])
        self.assertEqual(len(self.sd.archive_list("t")), 1)
        evs = self.events()
        kinds = [(e["type"], e.get("text", "")) for e in evs]
        cleared = kinds.index(("cleared", ""))
        notice = next(i for i, k in enumerate(kinds) if k[0] == "notice" and k[1].startswith("New conversation"))
        user = kinds.index(("user", "What is the weather in Zagreb?"))
        self.assertLess(cleared, notice)
        self.assertLess(notice, user)
        self.assertGreaterEqual(self.s.last_used, start)

    def test_last_used_survives_a_restart(self):
        self.turn("Fix the parser in tools/x.py", "Done, the parser is fixed.", 700)
        self.s.save()
        again = self.sd.Session.load("t", self.ws)
        self.assertAlmostEqual(again.last_used, self.now - 700, delta=0.01)
        again.mcp.close()
        path = self.tmp / "sessions" / "t.json"                 # a file from before: the last turn's end event
        data = json.loads(path.read_text())
        data.pop("last_used")
        data["events"] += [{"type": "turn_end", "seq": 90, "ts": 1000.0}, {"type": "turn_end", "seq": 91, "ts": 2000.0},
                           {"type": "state", "seq": 92, "ts": 3000.0}]
        path.write_text(json.dumps(data))
        old = self.sd.Session.load("t", self.ws)
        self.assertEqual(old.last_used, 2000.0)
        old.mcp.close()

    def test_asks_user(self):
        for reply, want in (("Want me to fix it? 🐾", True), ("**Which one?**", True), ("_Ready?_", True),
                            ("Shall I (or not)?)", True), ("Done. 🐾", False), ("Is it `x?`. Yes.", False),
                            ("Run:\n```\nprint('ok?')\n```", False), ("", False)):
            self.assertIs(self.sd.asks_user(reply), want, reply)

    def test_short_answer(self):
        for text in ("yes", "Yes, please.", "yeah go ahead", "Sure, add the test", "no thanks", "Nope.", "ok",
                     "Okay, do it", "um, yes", "the second one", "second one", "2", "option 3", "number 2", "2nd",
                     "go ahead", "do it", "both", "Let’s do it", "sounds good", "da", "Može", "ne znam", "hmm",
                     "Yes, and also update the docs please"):
            self.assertTrue(self.sd.short_answer(text), text)
        for text in ("hi there", "Hi", "what is the weather?", "Okay, play some music", "Da li pada kiša?",
                     "Može li pustiti muziku", "do you know the weather", "the weather in Zagreb", "Thanks!",
                     "please check the printer", "number of files?", "first check the logs then restart", "",
                     "yes " + "and more " * 6):
            self.assertFalse(self.sd.short_answer(text), text)


if __name__ == "__main__":
    unittest.main()
