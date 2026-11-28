"""serve/test_workspace_ops.py - D.L. AI file manager routes (serve/ray_files.py over tools/dl_files.py): trash and
restore, move, copy, rename, batch rename, mkdir, unzip, zip download by ticket, and /api/workspace/delete now
moving to the trash (against the mock engine; no GPU).

    python -m unittest serve.test_workspace_ops -v
"""
from __future__ import annotations

import http.client
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serve import server  # noqa: E402
from serve import ray_files  # noqa: E402
from serve.frontend import ChatTemplate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-key-for-file-ops"


class WorkspaceOps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name).resolve()
        self.patch = mock.patch.object(server, "WORKSPACE_DIR", self.ws)
        self.patch.start()
        tok = server.ByteTokenizer()
        self.svc = server.Service(server.MockEngine(tok, "</think>\n\nok", max_context=4096), tok,
                                  ChatTemplate(ROOT / "serve/chat_template.jinja"))
        self.svc.api_key = KEY
        self.httpd = server.serve(self.svc, port=0)
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.patch.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, auth=True):
        h = {"Content-Type": "application/json"} if body is not None else {}
        if auth:
            h["Authorization"] = f"Bearer {KEY}"
        h.update(headers or {})
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, raw
        finally:
            c.close()

    def post(self, path, body, **kw):
        return self.req("POST", path, body, **kw)

    def w(self, rel, text="x"):
        p = self.ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    # ---------------------------------------------------------------- guards

    def test_needs_key_json_and_own_page(self):
        self.w("a.txt")
        status, _ = self.post("/api/workspace/trash", {"paths": ["a.txt"]}, auth=False)
        self.assertEqual(status, 401)
        status, _ = self.req("POST", "/api/workspace/trash", b'{"paths": ["a.txt"]}',
                             headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, _ = self.post("/api/workspace/trash", {"paths": ["a.txt"]},
                              headers={"Origin": "https://elsewhere.example"})
        self.assertEqual(status, 403)
        status, _ = self.req("GET", "/api/workspace/trash", auth=False)
        self.assertEqual(status, 401)
        self.assertTrue((self.ws / "a.txt").exists())

    def test_bad_requests_are_400(self):
        for path, body in (("/api/workspace/trash", {"paths": "a.txt"}),
                           ("/api/workspace/move", {"paths": ["a"], "dest": 3}),
                           ("/api/workspace/rename", {"path": "a.txt", "name": "../x"}),
                           ("/api/workspace/mkdir", {"path": "../out"}),
                           ("/api/workspace/batch-rename", {"paths": [], "start": "1"}),
                           ("/api/workspace/trash", [1, 2])):
            self.w("a.txt")
            status, body = self.post(path, body)
            self.assertEqual(status, 400, path)
            self.assertIn("message", body["error"])

    # ---------------------------------------------------------------- operations

    def test_delete_route_now_trashes(self):
        self.w("old.txt", "keep me")
        status, body = self.post("/api/workspace/delete", {"file": "old.txt"})
        self.assertEqual(status, 200)
        self.assertFalse((self.ws / "old.txt").exists())
        status, listing = self.req("GET", "/api/workspace/trash")
        self.assertEqual([i["path"] for i in listing["items"]], ["old.txt"])
        self.assertEqual(listing["items"][0]["id"], body["trash_id"])
        status, r = self.post("/api/workspace/restore", {"ids": [body["trash_id"]]})
        self.assertEqual((status, r["done"][0]["path"]), (200, "old.txt"))
        self.assertEqual((self.ws / "old.txt").read_text(), "keep me")

    def test_trash_is_hidden_from_the_listing(self):
        self.w("a.txt")
        self.post("/api/workspace/trash", {"paths": ["a.txt"]})
        status, listing = self.req("GET", "/api/workspace/files")
        self.assertEqual(listing["files"], [])

    def test_move_with_conflict_round_trip(self):
        self.w("a.txt", "new")
        self.w("d/a.txt", "old")
        status, r = self.post("/api/workspace/move", {"paths": ["a.txt"], "dest": "d"})
        self.assertEqual((status, [c["target"] for c in r["conflicts"]]), (200, ["d/a.txt"]))
        self.assertTrue((self.ws / "a.txt").exists())
        status, r = self.post("/api/workspace/move", {"paths": ["a.txt"], "dest": "d",
                                                      "decisions": {"d/a.txt": "keep_both"}})
        self.assertEqual(r["done"][0]["to"], "d/a (2).txt")

    def test_copy_duplicate_rename_mkdir(self):
        self.w("a.txt")
        self.assertEqual(self.post("/api/workspace/mkdir", {"path": "new/folder"})[0], 200)
        self.assertTrue((self.ws / "new/folder").is_dir())
        status, r = self.post("/api/workspace/copy", {"paths": ["a.txt"], "dest": "new"})
        self.assertEqual(r["done"][0]["to"], "new/a.txt")
        status, r = self.post("/api/workspace/duplicate", {"paths": ["a.txt"]})
        self.assertEqual(r["done"][0]["to"], "a (2).txt")
        status, r = self.post("/api/workspace/rename", {"path": "a (2).txt", "name": "b.txt"})
        self.assertEqual(r["done"][0]["to"], "b.txt")

    def test_batch_rename_preview_then_apply(self):
        self.w("IMG 1.jpg")
        self.w("IMG 2.jpg")
        body = {"paths": ["IMG 1.jpg", "IMG 2.jpg"], "pattern": "trip-{n:02}"}
        status, r = self.post("/api/workspace/batch-rename", body)
        self.assertEqual([p["new_name"] for p in r["preview"]], ["trip-01.jpg", "trip-02.jpg"])
        self.assertTrue((self.ws / "IMG 1.jpg").exists())
        status, r = self.post("/api/workspace/batch-rename", {**body, "preview": False})
        self.assertEqual(sorted(p.name for p in self.ws.iterdir() if not p.name.startswith(".")),
                         ["trip-01.jpg", "trip-02.jpg"])

    def test_unzip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("inner/x.txt", "x")
        (self.ws / "pack.zip").write_bytes(buf.getvalue())
        status, r = self.post("/api/workspace/unzip", {"path": "pack.zip"})
        self.assertEqual((status, r["done"][0]["to"]), (200, "pack/inner"))
        self.assertEqual((self.ws / "pack/inner/x.txt").read_text(), "x")

    def test_empty_trash_needs_ids_or_all(self):
        self.w("a.txt")
        self.w("b.txt")
        self.post("/api/workspace/trash", {"paths": ["a.txt", "b.txt"]})
        self.assertEqual(self.post("/api/workspace/trash/empty", {})[0], 400)
        status, r = self.post("/api/workspace/trash/empty", {"all": True})
        self.assertEqual(len(r["done"]), 2)
        self.assertEqual(self.req("GET", "/api/workspace/trash")[1]["items"], [])

    def test_zip_ticket_downloads_once_and_is_cleaned_up(self):
        self.w("p/a.txt", "a")
        self.w("p/b.txt", "b")
        status, r = self.post("/api/workspace/zip-ticket", {"paths": ["p"]})
        self.assertEqual((status, r["name"]), (200, "p.zip"))
        status, raw = self.req("GET", "/" + r["url"], auth=False)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            self.assertEqual(sorted(zf.namelist()), ["p/a.txt", "p/b.txt"])
        # gone once sent (the server removes it just after the last byte, so the client may be a moment ahead)
        import time
        for _ in range(50):
            if not list((self.ws / ray_files.ZIP_DIR).iterdir()):
                break
            time.sleep(0.05)
        self.assertEqual(list((self.ws / ray_files.ZIP_DIR).iterdir()), [])
        self.assertEqual(self.req("GET", "/" + r["url"], auth=False)[0], 403)  # single use

    def test_unfetched_zips_are_swept(self):
        self.w("a.txt")
        status, r = self.post("/api/workspace/zip-ticket", {"paths": ["a.txt"]})
        made = list((self.ws / ray_files.ZIP_DIR).iterdir())
        self.assertEqual(len(made), 1)
        import time
        ray_files.sweep_zips(self.ws, now=time.time() + ray_files.ZIP_KEEP_S + 5)
        self.assertEqual(list((self.ws / ray_files.ZIP_DIR).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
