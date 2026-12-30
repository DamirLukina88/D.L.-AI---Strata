"""run_command (tools/dl_tools_impl.py): a child left in the background without a redirect kept the output pipe open,
so the call waited the whole 120 s and said only "timed out"; on a timeout only the shell was killed (the rest of
`a && b` or a pipeline ran on) and what had been printed was thrown away.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_run_command.py
"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_tools_impl as impl  # noqa: E402


class RunCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)
        logs = mock.patch.object(impl, "RUN_LOG_DIR", self.ws / "run-logs")   # never the real ~/.cache
        logs.start()
        self.addCleanup(logs.stop)

    def run_cmd(self, cmd, timeout=5.0):
        with mock.patch.object(impl, "RUN_COMMAND_TIMEOUT_S", timeout):
            return impl.tool_run_command({"CommandLine": cmd}, self.ws)

    def test_a_background_child_does_not_hold_the_call(self):
        t0 = time.monotonic()
        out = self.run_cmd("sleep 3 & echo started", timeout=10)
        self.assertLess(time.monotonic() - t0, 2.5)
        self.assertIn("started", out)
        self.assertIn("exited with code 0", out)

    def test_a_timeout_keeps_the_output_and_ends_the_group(self):
        mark = self.ws / "ran-on"
        out = self.run_cmd(f"echo before; sleep 2 && touch {mark}", timeout=0.5)
        self.assertIn("before", out)
        self.assertIn("timed out", out)
        time.sleep(2.5)
        self.assertFalse(mark.exists(), "the rest of `a && b` ran on after the timeout")

    def test_a_detached_command_logs_to_a_named_file_on_disk(self):
        # round 2: its child kept writing into an unlinked file in /tmp (tmpfs: RAM nobody could see or read)
        with tempfile.TemporaryDirectory() as logs, mock.patch.object(impl, "RUN_LOG_DIR", Path(logs)):
            out = self.run_cmd("(sleep 0.3; echo later) & echo now", timeout=10)
            self.assertIn("now", out)
            self.assertIn("writes on to", out)
            time.sleep(0.8)
            outs = list(Path(logs).glob("cmd-*.out"))
            self.assertEqual(len(outs), 1)
            self.assertIn("later", outs[0].read_text())

    def test_the_users_own_command_keeps_the_terminal(self):
        with mock.patch.object(impl.subprocess, "Popen", wraps=impl.subprocess.Popen) as popen:
            impl.tool_run_command({"CommandLine": "true"}, self.ws, interactive=True)
        kw = popen.call_args.kwargs
        self.assertIsNone(kw["stdin"])
        self.assertFalse(kw["start_new_session"])

    def test_the_users_own_command_still_times_out(self):
        with mock.patch.object(impl, "RUN_COMMAND_TIMEOUT_S", 0.5):
            t0 = time.monotonic()
            out = impl.tool_run_command({"CommandLine": "sleep 30"}, self.ws, interactive=True)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("timed out", out)

    def test_the_users_own_commands_children_end_too(self):
        import psutil
        with mock.patch.object(impl, "RUN_COMMAND_TIMEOUT_S", 0.5):
            impl.tool_run_command({"CommandLine": "sleep 47.31; echo hi"}, self.ws, interactive=True)
        time.sleep(0.3)
        left = [p for p in psutil.process_iter(["cmdline"]) if p.info["cmdline"] == ["sleep", "47.31"]]
        for p in left:
            p.kill()
        self.assertEqual(left, [])

    def test_exit_code_and_stderr(self):
        out = self.run_cmd("echo out; echo err >&2; exit 3")
        self.assertIn("out", out)
        self.assertIn("Stderr:\nerr", out)
        self.assertIn("exited with code 3", out)


class ReplaceFileContent(unittest.TestCase):
    """replace_file_content read with universal newlines and errors="replace": a CRLF file came back LF, a byte that
    was not UTF-8 became U+FFFD, and an empty TargetContent put the replacement at the top of the file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)

    def edit(self, data: bytes, target, repl):
        p = self.ws / "f.txt"
        p.write_bytes(data)
        out = impl.tool_replace_file_content({"TargetFile": str(p), "TargetContent": target,
                                              "ReplacementContent": repl}, self.ws)
        return out, p.read_bytes()

    def test_crlf_stays_crlf(self):
        out, data = self.edit(b"line1\r\nline2\r\nline3\r\n", "line2\nline3", "LINE2\nLINE3")
        self.assertIn("Successfully", out)
        self.assertEqual(data, b"line1\r\nLINE2\r\nLINE3\r\n")

    def test_a_one_line_target_in_a_crlf_file_gets_crlf_replacement_lines(self):
        out, data = self.edit(b"one\r\ntwo\r\n", "one", "one\nhalf")
        self.assertEqual(data, b"one\r\nhalf\r\ntwo\r\n")

    def test_lf_stays_lf(self):
        out, data = self.edit(b"a\nb\n", "b", "B")
        self.assertEqual(data, b"a\nB\n")

    def test_not_utf8_is_refused_untouched(self):
        out, data = self.edit(b"caf\xe9\nx\n", "x", "y")
        self.assertIn("not UTF-8", out)
        self.assertEqual(data, b"caf\xe9\nx\n")

    def test_empty_target_is_refused(self):
        out, data = self.edit(b"hello\n", "", "X")
        self.assertIn("empty", out)
        self.assertEqual(data, b"hello\n")


class FailedEditShowsTheFile(unittest.TestCase):
    """A target that was not found answered with the path alone (about 60 of 1,090 saved edits, 2026-12-30).  Now it
    says that the change is already there, or shows the closest current lines; the file is never touched."""

    CODE = ("function press(code) {\n"
            "  IN.pressed.add(code);\n"
            "  if (action === 'left') {\n"
            "    IN.dasDir = DIR_OF[action]; IN.dasTimer = 0;\n"
            "    applyAction(action);\n"
            "  }\n"
            "}\n")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)

    def miss(self, text: str, target: str, repl: str = "something else entirely") -> str:
        p = self.ws / "f.txt"
        p.write_bytes(text.encode())
        out = impl.tool_replace_file_content({"TargetFile": str(p), "TargetContent": target,
                                              "ReplacementContent": repl}, self.ws)
        self.assertTrue(out.startswith(f"Error: TargetContent not found in {p}"), out)
        self.assertEqual(p.read_bytes(), text.encode())
        return out

    def test_lines_changed_since_are_shown_with_their_numbers(self):
        out = self.miss(self.CODE, "  if (action === 'left') {\n    const d = DIR_OF[action];\n    applyAction(action);\n")
        self.assertIn("\n3:   if (action === 'left') {", out)
        self.assertIn("\n4:     IN.dasDir = DIR_OF[action]; IN.dasTimer = 0;", out)
        self.assertNotIn("already in the file", out)

    def test_other_spacing_and_copied_line_numbers_find_the_place(self):
        for target in ("      applyAction( action );", "5:   applyAction(action);\n6:   }"):
            self.assertIn("\n5:     applyAction(action);", self.miss(self.CODE, target))

    def test_one_line_remembered_slightly_wrong(self):
        out = self.miss(self.CODE, "    IN.dasDir = DIR_OF[action]; IN.dasTimer = 10;")
        self.assertIn("\n4:     IN.dasDir = DIR_OF[action]; IN.dasTimer = 0;", out)

    def test_a_change_already_made_is_said(self):
        out = self.miss(self.CODE, "  IN.pressed.push(code);", "  IN.pressed.add(code);")
        self.assertIn("already in the file, at line 2", out)
        self.assertIn("do not send it again", out)

    def test_a_replacement_elsewhere_is_no_proof_while_the_old_lines_stand(self):
        out = self.miss("log('ready now');\nfoo(1);\nlog('waiting');\n", "foo(1);\n  log('waiting');", "log('ready now');")
        self.assertNotIn("already in the file", out)
        self.assertIn("\n2: foo(1);\n3: log('waiting');", out)

    def test_nothing_similar_and_brackets_alone(self):
        self.assertIn("Nothing similar", self.miss(self.CODE, "SELECT name FROM customers WHERE id = 7"))
        self.assertIn("Nothing similar", self.miss("}\n}\n", "}\nSELECT name FROM customers"))

    def test_crlf_file(self):
        out = self.miss("one = 1\r\ntwo = 2\r\n", "one = 1\nthree = 3\n")
        self.assertIn("\n1: one = 1\n2: two = 2\n", out)

    def test_a_long_place_is_cut(self):
        text = "".join(f"line number {i} {'x' * 200}\n" for i in range(60))
        out = self.miss(text, text.replace("number 5 ", "number five ", 1))
        self.assertLess(len(out), impl.NEAREST_CHARS + 600)
        self.assertIn("view_file shows the rest", out)

    def test_lines_that_hold_a_secret_are_not_shown(self):
        with mock.patch.object(impl, "scan_secrets_in_text", return_value=(False, "a key")):
            out = self.miss(self.CODE, "      applyAction( action );")
        self.assertNotIn("closest current lines", out)
        self.assertIn("view_file it", out)


class Context7Call(unittest.TestCase):
    """call_context7_mcp_raw read the server's stdout with no deadline (a hung server held the turn) and left the
    process unreaped."""

    def test_a_silent_server_times_out_and_is_ended(self):
        procs = []
        real = impl.subprocess.Popen

        def popen(*a, **k):
            procs.append(real(*a, **k))
            return procs[-1]
        with mock.patch.object(impl, "CONTEXT7_CMD", [sys.executable, "-c", "import time; time.sleep(30)"]), \
                mock.patch.object(impl, "CONTEXT7_TIMEOUT_S", 0.5), mock.patch.object(impl.subprocess, "Popen", popen):
            t0 = time.monotonic()
            out = impl.call_context7_mcp_raw("resolve-library-id", {"libraryName": "x"})
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("no answer", out)
        self.assertIsNotNone(procs[0].poll())

    def test_an_answer_is_read(self):
        reply = '{"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "docs here"}]}}'
        script = f"import sys\nfor i, line in enumerate(sys.stdin):\n    if i == 1:\n        print({reply!r}, flush=True)\n"
        with mock.patch.object(impl, "CONTEXT7_CMD", [sys.executable, "-c", script]):
            self.assertEqual(impl.call_context7_mcp_raw("get-library-docs", {}), "docs here")


class ViewFileImage(unittest.TestCase):
    """view_file said "shown to you as an image" for a picture outside the workspace, which is never attached."""

    def test_inside_is_shown_outside_says_so(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            ws, other = Path(a), Path(b)
            (ws / "in.png").write_bytes(b"\x89PNG")
            (other / "out.png").write_bytes(b"\x89PNG")
            with mock.patch.dict(impl.os.environ, {"STRATA_WORKSPACE_DIR": ""}):
                self.assertIn("shown to you as an image", impl.tool_view_file({"AbsolutePath": str(ws / "in.png")}, ws))
                out = impl.tool_view_file({"AbsolutePath": str(other / "out.png")}, ws)
        self.assertIn("not shown", out)
        self.assertNotIn("[[image:", out)


if __name__ == "__main__":
    unittest.main()
