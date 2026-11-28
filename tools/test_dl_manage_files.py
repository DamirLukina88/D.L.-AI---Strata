"""Ray's manage_files tool (dl_tools_impl.tool_manage_files over dl_files): dispatch, plan mode, the two roots (the
session workspace and the server workspace), keep_both by default, and the memory store left alone.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_manage_files.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_boundary  # noqa: E402
import dl_cli  # noqa: E402
import dl_files  # noqa: E402


class ManageFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.ws = base / "project"
        self.srv = base / "server-ws"
        self.store = base / "memory-store"
        for d in (self.ws, self.srv, self.store):
            d.mkdir()
        env = mock.patch.dict(os.environ, {"STRATA_WORKSPACE_DIR": str(self.srv)})
        env.start()
        self.addCleanup(env.stop)
        store = mock.patch.object(dl_boundary, "memory_store", lambda: self.store)
        store.start()
        self.addCleanup(store.stop)

    def run_tool(self, mode="act", **args):
        # an agent turn (user_text set), YOLO so no approval card would be needed either way
        return dl_cli.dispatch_dl_tool("manage_files", args, self.ws, mode=mode,
                                       session_context={"user_text": "tidy the files", "yolo": True})

    def w(self, p, text="x"):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def test_offered_in_act_mode_only(self):
        act = [t["function"]["name"] for t in dl_cli.get_active_tools(self.ws, "act")]
        plan = [t["function"]["name"] for t in dl_cli.get_active_tools(self.ws, "plan")]
        self.assertIn("manage_files", act)
        self.assertNotIn("manage_files", plan)
        self.w(self.ws / "a.txt")
        out = self.run_tool(mode="plan", action="trash", paths=["a.txt"])
        self.assertIn("PLAN MODE", out)
        self.assertTrue((self.ws / "a.txt").exists())

    def test_trash_list_restore(self):
        self.w(self.ws / "old" / "notes.txt", "n")
        out = self.run_tool(action="trash", paths=["old"])
        self.assertIn("Moved to the trash 1", out)
        self.assertFalse((self.ws / "old").exists())
        tid = dl_files.list_trash(self.ws)[0]["id"]
        self.assertIn(tid, out)
        self.assertIn(tid, self.run_tool(action="list_trash"))
        out = self.run_tool(action="restore", paths=[tid])
        self.assertIn("Restored 1", out)
        self.assertEqual((self.ws / "old" / "notes.txt").read_text(), "n")
        self.assertIn("not in the trash", self.run_tool(action="restore", paths=["1-deadbeef"]))

    def test_keep_both_is_the_default(self):
        self.w(self.ws / "a.txt", "new")
        self.w(self.ws / "d" / "a.txt", "old")
        out = self.run_tool(action="move", paths=["a.txt"], destination="d")
        self.assertIn("a.txt -> d/a (2).txt", out)
        self.assertEqual((self.ws / "d" / "a.txt").read_text(), "old")
        self.w(self.ws / "b.txt", "B")
        self.w(self.ws / "d" / "b.txt", "oldB")
        out = self.run_tool(action="move", paths=["b.txt"], destination="d", on_conflict="replace")
        self.assertIn("Replaced items are in the trash", out)
        self.assertEqual((self.ws / "d" / "b.txt").read_text(), "B")

    def test_into_the_server_workspace_and_back(self):
        self.w(self.ws / "report.pdf", "r")
        out = self.run_tool(action="copy", paths=["report.pdf"], destination=str(self.srv))
        self.assertIn(f"report.pdf -> {self.srv / 'report.pdf'}", out)
        self.assertTrue((self.srv / "report.pdf").exists())
        out = self.run_tool(action="trash", paths=[str(self.srv / "report.pdf")])
        self.assertIn("Moved to the trash 1", out)
        self.assertTrue((self.srv / ".trash").is_dir())        # the server workspace's own trash
        self.assertFalse((self.ws / ".trash").exists())

    def test_outside_both_roots_is_refused(self):
        outside = self.w(Path(self.tmp.name) / "elsewhere.txt")
        out = self.run_tool(action="trash", paths=[str(outside)])
        self.assertTrue(out.startswith("Error:"), out)
        self.assertIn("run_command", out)
        self.assertTrue(outside.exists())
        out = self.run_tool(action="move", paths=["../elsewhere.txt"], destination=".")
        self.assertTrue(out.startswith("Error:"), out)

    def test_memory_store_is_refused(self):
        with mock.patch.dict(os.environ, {"STRATA_WORKSPACE_DIR": str(self.store)}):
            self.w(self.store / "page.md")
            out = self.run_tool(action="trash", paths=[str(self.store / "page.md")])
        self.assertTrue(out.startswith("Refused"), out)
        self.assertTrue((self.store / "page.md").exists())

    def test_rename_batch_mkdir_zip_unzip(self):
        self.w(self.ws / "IMG 1.jpg")
        self.w(self.ws / "IMG 2.jpg")
        self.assertIn("Renamed 2", self.run_tool(action="batch_rename", paths=["IMG 1.jpg", "IMG 2.jpg"],
                                                 pattern="trip-{n:02}"))
        self.assertTrue((self.ws / "trip-02.jpg").exists())
        self.assertIn("Renamed 1", self.run_tool(action="rename", paths=["trip-01.jpg"], new_name="first.jpg"))
        self.assertIn("rename takes one path", self.run_tool(action="rename", paths=["a", "b"], new_name="c"))
        self.assertIn("Made 1", self.run_tool(action="mkdir", paths=["pics/2026"]))
        out = self.run_tool(action="zip", paths=["first.jpg", "trip-02.jpg"], destination="pics/trip.zip")
        self.assertIn("pics/trip.zip", out)
        self.assertFalse(any(p.name.startswith(".ray-zip-") for p in self.ws.iterdir()))
        out = self.run_tool(action="unzip", paths=["pics/trip.zip"])
        self.assertIn("Unpacked 2", out)
        self.assertTrue((self.ws / "pics" / "trip" / "first.jpg").exists())
        out = self.run_tool(action="zip", paths=["first.jpg"], destination="pics/trip.zip")
        self.assertIn("pics/trip (2).zip", out)                   # keep both

    def test_bad_arguments(self):
        self.assertIn("action must be", self.run_tool(action="nuke", paths=["a"]))
        self.assertIn("needs paths", self.run_tool(action="trash"))
        self.assertIn("needs destination", self.run_tool(action="move", paths=["a"]))
        self.assertIn("on_conflict", self.run_tool(action="move", paths=["a"], destination="d", on_conflict="x"))


if __name__ == "__main__":
    unittest.main()
