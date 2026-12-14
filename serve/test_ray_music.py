"""Tests for serve/ray_music.py: ARL storage, path confinement, ~/Music browsing & trash,
auto-sync queue, HTTP routes, Range streaming, and auth/Origin guards."""
from __future__ import annotations

import json
import os
import stat
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import serve.ray_music as ray_music
import serve.server as srv


class MusicManagerUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.music_dir = root / "Music"
        self.config_dir = root / "config"
        self.state_dir = root / "state"
        self.mgr = ray_music.MusicManager(
            music_dir=self.music_dir,
            config_dir=self.config_dir,
            state_dir=self.state_dir,
        )
        # Create sample tracks
        alb = self.music_dir / "Daft Punk" / "Discovery"
        alb.mkdir(parents=True)
        (alb / "01 One More Time.flac").write_bytes(b"fLaC" + b"\x00" * 1024)
        (alb / "02 Aerodynamic.flac").write_bytes(b"fLaC" + b"\x00" * 2048)

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_blocks_traversal_and_hidden(self):
        self.assertIsNone(self.mgr.resolve_music_path("../etc/passwd"))
        self.assertIsNone(self.mgr.resolve_music_path(".staging/foo.flac"))
        self.assertIsNone(self.mgr.resolve_music_path(".trash/foo.flac"))
        self.assertIsNone(self.mgr.resolve_music_path("Daft Punk/.hidden.flac"))
        p = self.mgr.resolve_music_path("Daft Punk/Discovery/01 One More Time.flac")
        self.assertIsNotNone(p)
        self.assertTrue(p.is_file())

    def test_list_library_and_search(self):
        root_res = self.mgr.list_library()
        names = [x["name"] for x in root_res["items"]]
        self.assertEqual(names, ["Daft Punk"])
        self.assertEqual(root_res["items"][0]["tracks"], 2)

        q_res = self.mgr.list_library(query="aerodynamic")
        self.assertEqual(len(q_res["items"]), 1)
        self.assertTrue(q_res["items"][0]["path"].endswith("02 Aerodynamic.flac"))

    def test_trash_moves_safely_into_dot_trash(self):
        res = self.mgr.trash_library_item("Daft Punk/Discovery/02 Aerodynamic.flac")
        self.assertTrue(res["ok"])
        self.assertFalse((self.music_dir / "Daft Punk" / "Discovery" / "02 Aerodynamic.flac").exists())
        items = ray_music.dl_files.list_trash(self.music_dir)       # the File Manager's trash sees it
        self.assertEqual([(i["path"], i["id"]) for i in items], [("Daft Punk/Discovery/02 Aerodynamic.flac", res["trash_id"])])

    def test_trashed_folder_survives_file_manager_listing_and_restores(self):
        # a bare .trash/<stamp>-<name> folder used to be deleted for good by dl_files' half-written-entry cleanup
        res = self.mgr.trash_library_item("Daft Punk/Discovery")
        ray_music.dl_files.list_trash(self.music_dir)
        ray_music.dl_files.restore(self.music_dir, [res["trash_id"]])
        self.assertTrue((self.music_dir / "Daft Punk" / "Discovery" / "02 Aerodynamic.flac").is_file())

    def test_write_rip_config_permissions_and_no_deezloader(self):
        default_cfg = Path(self.tmp.name) / "default.toml"
        default_cfg.write_text('[deezer]\narl = ""\nuse_deezloader = true\n', encoding="utf-8")
        with mock.patch.object(self.mgr, "tools", return_value={"ripDefaultConfig": str(default_cfg)}):
            arl = "a" * 96
            self.mgr.write_rip_config(arl)
        self.assertEqual(self.mgr.read_arl(), arl)
        mode = stat.S_IMODE(os.stat(self.mgr.rip_config).st_mode)
        self.assertEqual(mode, 0o600)
        text = self.mgr.rip_config.read_text(encoding="utf-8")
        self.assertIn("use_deezloader = false", text)

        # Public status never leaks the ARL string
        with mock.patch.object(self.mgr, "tools", return_value={"ffmpeg": "/bin/ffmpeg", "ffprobe": "/bin/ffprobe"}), \
             mock.patch.object(self.mgr, "check_account", return_value={"set": True, "checked": True, "valid": True, "lossless": True}):
            self.mgr._account = {"set": True, "checked": True, "valid": True, "lossless": True}
            pub = json.dumps(self.mgr.public_status())
        self.assertNotIn(arl, pub)

    def test_auto_sync_queue_and_delta_manifest(self):
        fake_bridge = mock.MagicMock()
        fake_bridge.get_status.return_value = {"connected": True}
        # Phone already has track 1 with exact same size, missing track 2
        t1_size = (self.music_dir / "Daft Punk" / "Discovery" / "01 One More Time.flac").stat().st_size
        manifest = json.dumps({"root": "/sdcard/Music", "files": {"Daft Punk/Discovery/01 One More Time.flac": t1_size}})
        calls = []

        def fake_enqueue(tool, args, timeout=25.0):
            calls.append((tool, args))
            if args.get("action") == "manifest":
                return manifest
            return "Synced 1 file(s) to /sdcard/Music."

        fake_bridge.enqueue_call.side_effect = fake_enqueue
        with mock.patch.object(srv, "PHONE_BRIDGE", fake_bridge):
            res = self.mgr.sync_to_phone(all_missing=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["synced"], 1)
        self.assertEqual(res["files"], ["Daft Punk/Discovery/02 Aerodynamic.flac"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["files"], ["Daft Punk/Discovery/02 Aerodynamic.flac"])


def _e(size, mtime=100):
    return {"size": size, "mtime": mtime}


class TwoWayPlanTests(unittest.TestCase):
    def test_one_side_only_new_or_deleted(self):
        snap = {"gone-on-phone.flac": {"size": 5, "pc_mtime": 100, "phone_mtime": 100},
                "gone-on-pc.flac": {"size": 6, "pc_mtime": 100, "phone_mtime": 100}}
        pc = {"new-on-pc.flac": _e(1), "gone-on-phone.flac": _e(5), "same.flac": _e(3)}
        phone = {"new-on-phone.flac": _e(2), "gone-on-pc.flac": _e(6), "same.flac": _e(3, 999)}
        plan = ray_music.plan_two_way(pc, phone, snap)
        self.assertEqual(plan["push"], ["new-on-pc.flac"])
        self.assertEqual(plan["pull"], ["new-on-phone.flac"])
        self.assertEqual(plan["delete_pc"], ["gone-on-phone.flac"])
        self.assertEqual(plan["delete_phone"], ["gone-on-pc.flac"])
        self.assertEqual(plan["in_sync"], 1)

    def test_first_sync_never_deletes(self):
        plan = ray_music.plan_two_way({"a.flac": _e(1)}, {"b.flac": _e(2)}, None)
        self.assertEqual((plan["push"], plan["pull"], plan["delete_pc"], plan["delete_phone"]),
                         (["a.flac"], ["b.flac"], [], []))

    def test_conflicts(self):
        snap = {"x.flac": {"size": 10, "pc_mtime": 100, "phone_mtime": 200}}
        # changed on the phone only (the PC copy is as it was): the phone wins even though it is smaller
        plan = ray_music.plan_two_way({"x.flac": _e(10, 100)}, {"x.flac": _e(8, 500)}, snap)
        self.assertEqual((plan["pull"], plan["replace_on_pc"], plan["push"]), (["x.flac"], ["x.flac"], []))
        # changed on the PC only
        plan = ray_music.plan_two_way({"x.flac": _e(12, 400)}, {"x.flac": _e(10, 200)}, snap)
        self.assertEqual((plan["push"], plan["replace_on_phone"], plan["pull"]), (["x.flac"], ["x.flac"], []))
        # changed on both: the bigger file wins
        plan = ray_music.plan_two_way({"x.flac": _e(9, 400)}, {"x.flac": _e(11, 500)}, snap)
        self.assertEqual(plan["pull"], ["x.flac"])
        self.assertEqual(plan["conflicts"][0]["why"], "bigger file")
        # no snapshot: bigger file wins
        plan = ray_music.plan_two_way({"x.flac": _e(20)}, {"x.flac": _e(11)}, None)
        self.assertEqual(plan["push"], ["x.flac"])

    def test_old_app_manifest_without_mtime_compares_sizes(self):
        snap = {"x.flac": {"size": 10, "pc_mtime": 100, "phone_mtime": None}}
        plan = ray_music.plan_two_way({"x.flac": _e(10, 100)}, {"x.flac": {"size": 7, "mtime": None}}, snap)
        self.assertEqual(plan["pull"], ["x.flac"])

    def test_hold_guards(self):
        snap = {f"{i}.flac": {"size": 1} for i in range(100)}
        few = {"push": [], "pull": [], "delete_pc": ["1.flac"], "delete_phone": []}
        self.assertEqual(ray_music.deletions_to_hold(few, {"a": 1}, {"a": 1}, snap), "")
        self.assertIn("phone lists no songs", ray_music.deletions_to_hold(few, {"a": 1}, {}, snap))
        many = {**few, "delete_pc": [f"{i}.flac" for i in range(26)]}
        self.assertIn("26 songs", ray_music.deletions_to_hold(many, {"a": 1}, {"a": 1}, snap))
        share = {**few, "delete_phone": [f"{i}.flac" for i in range(6)]}
        self.assertIn("7 of 20", ray_music.deletions_to_hold(share, {"a": 1}, {"a": 1}, dict(list(snap.items())[:20])))


class FakePhone:
    """The Android app's phone_music_files actions over an in-memory /sdcard/Music."""

    def __init__(self, mgr):
        self.mgr = mgr
        self.files: dict[str, bytes] = {}
        self.trash: list[str] = []
        self.connected = True

    def get_status(self):
        return {"connected": self.connected}

    def enqueue_call(self, tool, args, timeout=6.0):
        act, files = args.get("action"), list(args.get("files") or [])
        if act == "manifest":
            return json.dumps({"files": {k: {"s": len(v), "m": 100} for k, v in self.files.items()}})
        failed = []
        if act == "sync_from_pc":
            for rel in files:
                if rel not in self.files or args.get("overwrite"):
                    self.files[rel] = (self.mgr.music_dir / rel).read_bytes()
        elif act == "trash":
            for rel in files:
                if self.files.pop(rel, None) is not None:
                    self.trash.append(rel)
        elif act == "upload_to_pc":
            for rel in files:
                dest = self.mgr.music_dir / rel
                if dest.exists():
                    failed.append(rel)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(self.files[rel])
        elif act == "purge_trash":
            return "Removed 0 old item(s)."
        return "done\n" + json.dumps({"failed": failed})


class TwoWaySyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mgr = ray_music.MusicManager(music_dir=root / "Music", config_dir=root / "config", state_dir=root / "state")
        self.w("Artist/Album/01 PC Song.flac", b"pc" * 10)
        self.phone = FakePhone(self.mgr)
        self.phone.files["Phone Only/02 Phone Song.mp3"] = b"ph" * 7
        self.patch = mock.patch.object(srv, "PHONE_BRIDGE", self.phone)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def w(self, rel, data):
        p = self.mgr.music_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def test_first_sync_is_a_preview_until_confirmed_then_mirrors_deletions_to_trash(self):
        res = self.mgr.sync_two_way()
        self.assertTrue(res["preview"]["first_sync"])
        self.assertEqual(res["needs_confirm"]["counts"]["push"], 1)
        self.assertNotIn("Artist/Album/01 PC Song.flac", self.phone.files)       # nothing happened yet
        self.assertFalse(self.mgr.sync_state_file.exists())

        res = self.mgr.sync_two_way(confirm=True)
        self.assertEqual((res["counts"]["pushed"], res["counts"]["pulled"]), (1, 1))
        self.assertIsNone(res["needs_confirm"])
        self.assertIn("Artist/Album/01 PC Song.flac", self.phone.files)
        self.assertTrue((self.mgr.music_dir / "Phone Only/02 Phone Song.mp3").is_file())
        self.assertIn("Phone Only/02 Phone Song.mp3", self.mgr._load_sync_state())

        # deleted on the PC -> the phone's trash; deleted on the phone -> the PC's trash
        self.mgr.trash_library_item("Artist/Album/01 PC Song.flac")
        del self.phone.files["Phone Only/02 Phone Song.mp3"]
        res = self.mgr.sync_two_way()
        self.assertEqual((res["counts"]["trashed_phone"], res["counts"]["trashed_pc"]), (1, 1))
        self.assertEqual(self.phone.trash, ["Artist/Album/01 PC Song.flac"])
        self.assertFalse((self.mgr.music_dir / "Phone Only/02 Phone Song.mp3").exists())
        trashed = [i["path"] for i in ray_music.dl_files.list_trash(self.mgr.music_dir)]
        self.assertIn("Phone Only/02 Phone Song.mp3", trashed)
        self.assertEqual(self.mgr._load_sync_state(), {})
        # nothing comes back on the next run
        res = self.mgr.sync_two_way()
        self.assertEqual(res["message"], "Already in sync.")

    def test_empty_phone_holds_deletions_and_keeps_state(self):
        self.mgr.sync_two_way(confirm=True)
        self.phone.files.clear()                                  # an unmounted card or a lost permission
        res = self.mgr.sync_two_way()
        self.assertEqual(res["counts"]["held"], 2)
        self.assertIn("phone lists no songs", res["needs_confirm"]["hold_reason"])
        self.assertTrue((self.mgr.music_dir / "Artist/Album/01 PC Song.flac").is_file())
        self.assertEqual(len(self.mgr._load_sync_state()), 2)     # still known: not copied back as new
        self.assertTrue(self.mgr.two_way_status()["needs_confirm"])

    def test_conflict_loser_goes_to_trash(self):
        self.mgr.sync_two_way(confirm=True)
        self.phone.files["Artist/Album/01 PC Song.flac"] = b"x" * 50   # bigger, changed on the phone (size)
        res = self.mgr.sync_two_way()
        self.assertEqual(res["counts"]["conflicts"], 1)
        self.assertEqual((self.mgr.music_dir / "Artist/Album/01 PC Song.flac").read_bytes(), b"x" * 50)
        self.assertIn("Artist/Album/01 PC Song.flac", [i["path"] for i in ray_music.dl_files.list_trash(self.mgr.music_dir)])

    def test_offline_and_auto_needs_a_confirmed_first_sync(self):
        self.phone.connected = False
        self.assertEqual(self.mgr.sync_two_way()["message"], "Phone is offline.")
        self.phone.connected = True
        with mock.patch.object(self.mgr, "sync_two_way") as run:
            self.mgr.maybe_two_way_auto()                         # no state yet: never on its own
            run.assert_not_called()


class MusicHttpRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mgr = ray_music.MusicManager(
            music_dir=root / "Music",
            config_dir=root / "config",
            state_dir=root / "state",
        )
        sample = self.mgr.music_dir / "Artist" / "Album" / "01 Song.flac"
        sample.parent.mkdir(parents=True)
        sample.write_bytes(b"0123456789ABCDEF" * 10)

        self.orig_mgr = ray_music.MUSIC_MANAGER
        ray_music.MUSIC_MANAGER = self.mgr

        tok = srv.ByteTokenizer()
        engine = srv.MockEngine(tok, "ok", max_context=256)
        tpl = srv.ChatTemplate(Path(__file__).resolve().parent / "chat_template.jinja")
        self.svc = srv.Service(engine, tok, tpl)
        self.svc.api_key = "test-secret-key"
        self.httpd = srv.Server(("127.0.0.1", 0), srv.make_handler(self.svc))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        ray_music.MUSIC_MANAGER = self.orig_mgr
        self.tmp.cleanup()

    def _req(self, path: str, payload=None, headers=None):
        h = {"Authorization": "Bearer test-secret-key", **(headers or {})}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        return urllib.request.urlopen(req, timeout=5.0)

    def test_status_and_library_and_settings(self):
        with mock.patch.object(self.mgr, "tools", return_value={"ffmpeg": "/bin/ffmpeg", "ffprobe": "/bin/ffprobe"}), \
             mock.patch.object(self.mgr, "check_account", return_value={"set": False, "checked": True}):
            with self._req("/api/music/status") as r:
                self.assertEqual(r.status, 200)
                body = json.loads(r.read().decode())
                self.assertTrue(body["helper"])
                self.assertTrue(body["settings"]["auto_sync_phone"])

            with self._req("/api/music/settings", {"auto_sync_phone": False}) as r:
                body = json.loads(r.read().decode())
                self.assertFalse(body["settings"]["auto_sync_phone"])

        with self._req("/api/music/library") as r:
            body = json.loads(r.read().decode())
            self.assertEqual([x["name"] for x in body["items"]], ["Artist"])

    def test_music_stream_supports_range_and_requires_auth(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/ray/music/stream?file=Artist/Album/01%20Song.flac")
        self.assertEqual(ctx.exception.code, 401)

        with self._req("/v1/ray/music/stream?file=Artist/Album/01%20Song.flac", headers={"Range": "bytes=0-15"}) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.read(), b"0123456789ABCDEF")

    def _upload(self, rel, data, size=None, key=True):
        q = urllib.parse.urlencode({"file": rel, "size": len(data) if size is None else size})
        h = {"Content-Type": "application/octet-stream"}
        if key:
            h["Authorization"] = "Bearer test-secret-key"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/ray/music/upload?{q}", data=data, headers=h)
        return urllib.request.urlopen(req, timeout=5.0)

    def test_phone_upload_route(self):
        with self._upload("Phone/03 New.flac", b"fLaC-phone") as r:
            self.assertEqual(json.loads(r.read())["path"], "Phone/03 New.flac")
        self.assertEqual((self.mgr.music_dir / "Phone" / "03 New.flac").read_bytes(), b"fLaC-phone")
        for rel, data, size, key, code in (
            ("Phone/04.flac", b"abc", None, False, 401),        # the key
            ("../escape.flac", b"abc", None, True, 400),        # outside ~/Music
            (".trash/x.flac", b"abc", None, True, 400),         # internal folders
            ("Phone/notes.txt", b"abc", None, True, 400),       # songs only
            ("Phone/05.flac", b"abc", 99, True, 400),           # size must match
            ("Phone/03 New.flac", b"other", None, True, 409),   # never overwrites
        ):
            with self.assertRaises(urllib.error.HTTPError, msg=rel) as ctx:
                self._upload(rel, data, size, key)
            self.assertEqual(ctx.exception.code, code, rel)
        self.assertEqual((self.mgr.music_dir / "Phone" / "03 New.flac").read_bytes(), b"fLaC-phone")
        self.assertFalse((self.mgr.music_dir / "Phone" / "05.flac").exists())
        self.assertEqual(list((self.mgr.music_dir / ".staging").glob("upload-*")), [])

    def test_foreign_origin_blocked_on_music_post(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/music/settings", {"auto_sync_phone": True}, headers={"Origin": "https://evil.example"})
        self.assertEqual(ctx.exception.code, 403)

    def test_file_manager_music_root_list_download_zip_manage_and_security(self):
        import io
        import zipfile

        # Hidden staging folder must not appear in listing and cannot be mutated
        staging = self.mgr.music_dir / ".staging"
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "tmp.flac").write_bytes(b"tmp")

        # 1. List music root
        with self._req("/api/workspace/files?root=music") as r:
            body = json.loads(r.read().decode())
            self.assertEqual(body["root"], "music")
            self.assertEqual(Path(body["workspace"]).resolve(), self.mgr.music_dir.resolve())
            paths = {f["path"]: f for f in body["files"]}
            self.assertIn("Artist/Album/01 Song.flac", paths)
            self.assertEqual(paths["Artist/Album/01 Song.flac"]["kind"], "audio")
            self.assertFalse(any(p.startswith(".") for p in paths))

        # 2. Single-file download via download-ticket
        with self._req("/api/workspace/download-ticket", {"file": "Artist/Album/01 Song.flac", "root": "music"}) as r:
            url = json.loads(r.read().decode())["url"]
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/{url}", timeout=5.0) as r:
            self.assertEqual(r.read(), b"0123456789ABCDEF" * 10)

        # 3. Folder zip download + automatic cleanup of music_dir/.ray-zips
        with self._req("/api/workspace/zip-ticket", {"paths": ["Artist"], "root": "music"}) as r:
            zres = json.loads(r.read().decode())
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/{zres['url']}", timeout=5.0) as r:
            zbytes = r.read()
        with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
            self.assertIn("Artist/Album/01 Song.flac", zf.namelist())
        zips_dir = self.mgr.music_dir / ".ray-zips"
        # the server removes it just after the last byte, so the client may be a moment ahead
        import time
        for _ in range(50):
            if not (zips_dir.exists() and list(zips_dir.iterdir())):
                break
            time.sleep(0.05)
        self.assertEqual(list(zips_dir.iterdir()) if zips_dir.exists() else [], [])

        # 4. Upload raw bytes into music root
        up_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/workspace/upload?file=Uploads/02%20Track.flac&root=music",
            data=b"fLaCNEW",
            headers={"Authorization": "Bearer test-secret-key", "Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(up_req, timeout=5.0) as r:
            up_body = json.loads(r.read().decode())
            self.assertEqual(up_body["root"], "music")
        self.assertEqual((self.mgr.music_dir / "Uploads" / "02 Track.flac").read_bytes(), b"fLaCNEW")

        # 5. Manage operations: mkdir, rename, trash, list trash, restore
        with self._req("/api/workspace/mkdir", {"path": "Playlists", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Playlists").is_dir())

        with self._req("/api/workspace/rename", {"path": "Uploads/02 Track.flac", "name": "02 Renamed.flac", "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").is_file())

        with self._req("/api/workspace/trash", {"paths": ["Uploads/02 Renamed.flac"], "root": "music"}) as r:
            tr_res = json.loads(r.read().decode())
            tid = tr_res["done"][0]["id"]
        self.assertFalse((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").exists())

        with self._req("/api/workspace/trash?root=music") as r:
            trash_items = json.loads(r.read().decode())["items"]
            self.assertEqual([x["id"] for x in trash_items], [tid])

        with self._req("/api/workspace/restore", {"ids": [tid], "root": "music"}) as r:
            self.assertEqual(r.status, 200)
        self.assertTrue((self.mgr.music_dir / "Uploads" / "02 Renamed.flac").is_file())

        # 6. Security: reject unknown roots and internal .staging mutations
        for bad_root in ("etc", "../Music", "home"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(f"/api/workspace/files?root={urllib.request.quote(bad_root)}")
            self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/workspace/trash", {"paths": [".staging/tmp.flac"], "root": "music"})
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
