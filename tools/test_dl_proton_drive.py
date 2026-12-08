"""tools/test_dl_proton_drive.py - the Proton Drive built-in (tools/dl_proton_drive.py) against a fake `proton-drive`
program: listings, the not-signed-in answer, uploads and downloads kept inside the workspace, the conflict choices,
trash, sharing, and the registration.  No network, no Proton account.

    python tools/test_dl_proton_drive.py
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dl_mcp  # noqa: E402
import dl_proton_drive as pd  # noqa: E402

# The fake program logs its arguments (one JSON list per line) and answers like proton-drive 0.9.0 does with --json.
FAKE = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps(args) + "\\n")
    if os.environ.get("FAKE_SIGNED_OUT"):
        print("You need to login first", file=sys.stderr); sys.exit(1)
    cmd = args[:2]
    if cmd == ["filesystem", "list"] and args[-2] == "/":
        print(json.dumps([{"path": "/my-files"}, {"path": "/trash"}]))
    elif cmd == ["filesystem", "list"]:
        print("[")
        print(json.dumps({"uid": "a", "name": {"ok": True, "value": "report.pdf"}, "type": "file", "isShared": True,
                          "modificationTime": "2026-12-01T10:20:30.000Z",
                          "activeRevision": {"claimedSize": 2048}}) + ",")
        print(json.dumps({"uid": "b", "name": {"ok": True, "value": "Photos"}, "type": "folder", "isShared": False,
                          "modificationTime": "2026-11-02T08:00:00.000Z"}))
        print("]")
    elif cmd == ["filesystem", "trash"]:
        print(json.dumps([{"uid": "a", "ok": True}, {"uid": "b", "ok": os.environ.get("FAKE_TRASH_FAIL") is None,
                                                     "error": {"message": "locked"}}]))
    elif cmd == ["filesystem", "upload"] or cmd == ["filesystem", "download"]:
        print(json.dumps({"succeeded": 1, "failed": 0}))
    elif cmd == ["filesystem", "info"]:
        print(json.dumps({"name": {"ok": True, "value": "report.pdf"}, "type": "file", "isShared": False,
                          "creationTime": "2026-12-01T10:00:00.000Z", "keyAuthor": {"ok": True, "value": "x"}}))
    else:
        print(json.dumps({"ok": True}))
    """)


class DriveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ws = root / "ws"
        self.ws.mkdir()
        (self.ws / "out.txt").write_text("hello")
        (root / "secret.txt").write_text("not for the drive")
        self.cli = root / "proton-drive"
        self.cli.write_text(FAKE)
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.log = root / "log.jsonl"
        self.env = mock.patch.dict(os.environ, {"PROTON_DRIVE_CLI": str(self.cli), "FAKE_LOG": str(self.log)})
        self.env.start()
        dl_mcp.CALL.ctx = {"workspace": str(self.ws)}

    def tearDown(self):
        dl_mcp.CALL.ctx = None
        self.env.stop()
        self.tmp.cleanup()

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_list_shows_name_type_size_and_change(self):
        out = pd.call("list_files", {})
        self.assertIn("/my-files (2 items)", out)
        self.assertIn("report.pdf  (file, 2.0 KiB, changed 2026-12-01 10:20, shared)", out)
        self.assertIn("Photos  (folder, -, changed 2026-11-02 08:00)", out)
        self.assertEqual(self.calls()[-1], ["filesystem", "list", "/my-files", "--json"])

    def test_list_roots_and_type_filter(self):
        self.assertIn("/trash", pd.call("list_files", {"path": "/"}))
        pd.call("list_files", {"path": "/my-files/Docs", "type": "folder"})
        self.assertEqual(self.calls()[-1], ["filesystem", "list", "-t", "folder", "/my-files/Docs", "--json"])

    def test_not_signed_in_says_the_user_signs_in(self):
        with mock.patch.dict(os.environ, {"FAKE_SIGNED_OUT": "1"}):
            out = pd.call("list_files", {"path": "/my-files"})
        self.assertTrue(out.startswith("Error: Proton Drive is not signed in"), out)
        self.assertIn("Only the user can sign in", out)
        self.assertIn("auth login", out)

    def test_upload_keeps_to_the_workspace_and_renames_by_default(self):
        out = pd.call("upload", {"files": "out.txt", "folder": "/my-files/Reports"})
        self.assertTrue(out.startswith("Uploaded 1 item(s) to /my-files/Reports"), out)
        self.assertEqual(self.calls()[-1], ["filesystem", "upload", "-f", "rename", "-d", "merge",
                                            str(self.ws / "out.txt"), "/my-files/Reports", "--json"])
        pd.call("upload", {"files": ["out.txt"], "folder": "/my-files", "replace_existing": True})
        self.assertIn("create-new-revision", self.calls()[-1])
        n = len(self.calls())
        out = pd.call("upload", {"files": "../secret.txt", "folder": "/my-files"})
        self.assertIn("outside the workspace", out)
        out = pd.call("upload", {"files": "missing.txt", "folder": "/my-files"})
        self.assertIn("does not exist", out)
        self.assertEqual(len(self.calls()), n, "nothing outside the workspace reaches the program")

    def test_drive_paths_must_start_with_a_slash(self):
        out = pd.call("upload", {"files": "out.txt", "folder": "Reports"})
        self.assertIn("is not a Proton Drive path", out)
        self.assertIn("/my-files/Reports", out)

    def test_download_goes_into_a_workspace_folder(self):
        out = pd.call("download", {"paths": "/my-files/report.pdf", "to": "fetched"})
        self.assertTrue((self.ws / "fetched").is_dir())
        self.assertIn("Downloaded 1 item(s)", out)
        self.assertEqual(self.calls()[-1], ["filesystem", "download", "-f", "rename", "-d", "merge",
                                            "/my-files/report.pdf", str(self.ws / "fetched"), "--json"])
        self.assertIn("outside the workspace", pd.call("download", {"paths": "/my-files/x", "to": "/tmp"}))

    def test_trash_reports_items_it_could_not_move(self):
        self.assertIn("restorable", pd.call("trash", {"paths": ["/my-files/a", "/my-files/b"]}))
        with mock.patch.dict(os.environ, {"FAKE_TRASH_FAIL": "1"}):
            out = pd.call("trash", {"paths": ["/my-files/a", "/my-files/b"]})
        self.assertTrue(out.startswith("Error: some items were not moved"), out)

    def test_share_invites_each_address_as_viewer_by_default(self):
        out = pd.call("share", {"path": "/my-files/report.pdf", "emails": ["a@example.com", "b@example.com"],
                                "message": "for you"})
        self.assertEqual(out, "Invited a@example.com, b@example.com as viewer to /my-files/report.pdf")
        self.assertEqual(self.calls()[-1], ["sharing", "invite", "-u", "a@example.com", "-u", "b@example.com",
                                            "-r", "viewer", "-m", "for you", "/my-files/report.pdf", "--json"])

    def test_info_and_create_folder(self):
        self.assertIn("report.pdf  (file", pd.call("file_info", {"path": "/my-files/report.pdf"}))
        self.assertEqual(pd.call("create_folder", {"parent": "/my-files", "name": "New"}), "Created /my-files/New")
        self.assertIn("without /", pd.call("create_folder", {"parent": "/my-files", "name": "a/b"}))

    def test_a_missing_program_is_an_error_not_a_crash(self):
        with mock.patch.dict(os.environ, {"PROTON_DRIVE_CLI": str(self.cli.parent / "nope")}):
            self.assertIn("not installed", pd.call("list_files", {}))

    def test_no_sign_in_or_permanent_delete_tool(self):
        names = {t["name"] for t in pd.TOOLS}
        self.assertEqual(names, set(pd.HANDLERS))
        for word in ("login", "auth", "delete", "empty", "set_url", "public"):
            self.assertFalse(any(word in n for n in names), word)

    def test_registered_as_a_builtin(self):
        import dl_tools_impl  # noqa: F401  (registers the built-ins)
        tools, handler = dl_mcp.BUILTINS["protondrive"]
        # dl_tools_impl may import it as tools.dl_proton_drive: the same file, another module object
        self.assertEqual((handler.__name__, Path(handler.__code__.co_filename).resolve()),
                         ("call", Path(pd.__file__).resolve()))
        self.assertEqual([t["name"] for t in tools], [t["name"] for t in pd.TOOLS])


if __name__ == "__main__":
    unittest.main()
