"""dl_files: the workspace file operations behind the Server Workspace page and Ray's manage_files tool.

    cd tools && ../.venv/bin/python -m pytest -q test_dl_files.py
"""
import io
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dl_files as F  # noqa: E402
from dl_files import FileOpError  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "ws"
        self.root.mkdir()

    def w(self, rel, text="x"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p


class Paths(Base):
    def test_refused(self):
        for bad in ("", "/", "..", "a/../../x", ".trash", ".trash/x", "a\x00b"):
            with self.assertRaises(FileOpError, msg=bad):
                F.resolve(self.root, bad)
        self.assertEqual(F.resolve(self.root, "", allow_root=True), self.root)

    def test_symlinks_out_are_refused(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (self.root / "out").symlink_to(outside)
        with self.assertRaises(FileOpError):
            F.resolve(self.root, "out/secret")      # through a link out
        with self.assertRaises(FileOpError):
            F.resolve(self.root, "out")             # the link itself points out
        self.w("in/a.txt")
        (self.root / "inlink").symlink_to(self.root / "in")
        self.assertEqual(F.resolve(self.root, "inlink"), self.root / "inlink")   # not followed

    def test_leading_slash_and_backslash(self):
        self.assertEqual(F.resolve(self.root, "/a/b.txt"), self.root / "a" / "b.txt")
        self.assertEqual(F.resolve(self.root, "a\\b.txt"), self.root / "a" / "b.txt")

    def test_names(self):
        for bad in ("", ".", "..", "a/b", "a\\b", ".trash", "x" * 256):
            with self.assertRaises(FileOpError, msg=bad):
                F.check_name(bad)
        self.assertEqual(F.check_name(" ok.txt "), "ok.txt")

    def test_free_name(self):
        self.w("report.pdf")
        self.w("report (2).pdf")
        self.assertEqual(F.free_name(self.root / "report.pdf").name, "report (3).pdf")
        self.w("a.tar.gz")
        self.assertEqual(F.free_name(self.root / "a.tar.gz").name, "a (2).tar.gz")
        (self.root / "dir.v2").mkdir()
        self.assertEqual(F.free_name(self.root / "dir.v2").name, "dir.v2 (2)")


class Trash(Base):
    def test_round_trip(self):
        self.w("a/b.txt", "hello")
        self.w("c.txt")
        r = F.trash(self.root, ["a", "a/b.txt", "c.txt"])
        self.assertEqual(sorted(d["path"] for d in r["done"]), ["a", "c.txt"])
        self.assertEqual(r["skipped"][0]["path"], "a/b.txt")      # inside the trashed folder
        self.assertFalse((self.root / "a").exists())
        self.assertEqual((self.root / ".trash" / ".gitignore").read_text(), "*\n")
        items = F.list_trash(self.root)
        self.assertEqual({i["path"] for i in items}, {"a", "c.txt"})
        folder = next(i for i in items if i["path"] == "a")
        self.assertTrue(folder["is_dir"])
        self.assertEqual(folder["size"], 5)
        r = F.restore(self.root, [folder["id"]])
        self.assertEqual(r["done"][0]["path"], "a")
        self.assertEqual((self.root / "a/b.txt").read_text(), "hello")
        self.assertEqual(len(F.list_trash(self.root)), 1)

    def test_restore_remakes_folders_and_asks_on_clash(self):
        self.w("deep/er/x.txt", "old")
        tid = F.trash(self.root, ["deep/er/x.txt"])["trashed"][0]
        import shutil
        shutil.rmtree(self.root / "deep")
        self.assertEqual(F.restore(self.root, [tid])["done"][0]["path"], "deep/er/x.txt")
        tid = F.trash(self.root, ["deep/er/x.txt"])["trashed"][0]
        self.w("deep/er/x.txt", "new")
        r = F.restore(self.root, [tid])
        self.assertEqual(r["conflicts"][0]["target"], "deep/er/x.txt")
        self.assertEqual((self.root / "deep/er/x.txt").read_text(), "new")        # nothing changed
        r = F.restore(self.root, [tid], decisions={"deep/er/x.txt": "keep_both"})
        self.assertEqual(r["done"][0]["path"], "deep/er/x (2).txt")
        self.assertEqual((self.root / "deep/er/x (2).txt").read_text(), "old")

    def test_purge_after_30_days(self):
        self.w("old.txt")
        self.w("new.txt")
        now = time.time()
        F.trash(self.root, ["old.txt"], now=now - 31 * 86400)
        F.trash(self.root, ["new.txt"], now=now - 29 * 86400)
        self.assertEqual([i["path"] for i in F.list_trash(self.root, now=now)], ["new.txt"])

    def test_empty(self):
        self.w("a.txt")
        self.w("b.txt")
        ids = F.trash(self.root, ["a.txt", "b.txt"])["trashed"]
        self.assertEqual(len(F.empty_trash(self.root, [ids[0]])["done"]), 1)
        self.assertEqual(len(F.list_trash(self.root)), 1)
        self.assertEqual(F.empty_trash(self.root, ["../../etc"])["errors"][0]["path"], "../../etc")
        F.empty_trash(self.root)
        self.assertEqual(F.list_trash(self.root), [])

    def test_missing_and_bad_paths_do_not_stop_the_rest(self):
        self.w("ok.txt")
        r = F.trash(self.root, ["nope.txt", "../x", "ok.txt"])
        self.assertEqual([d["path"] for d in r["done"]], ["ok.txt"])
        self.assertEqual(len(r["errors"]), 2)


class MoveCopy(Base):
    def test_move_into_folder(self):
        self.w("a.txt")
        self.w("b/c.txt")
        (self.root / "dest").mkdir()
        r = F.move(self.root, ["a.txt", "b"], "dest")
        self.assertEqual(sorted(d["to"] for d in r["done"]), ["dest/a.txt", "dest/b"])
        self.assertTrue((self.root / "dest/b/c.txt").exists())

    def test_into_itself_refused(self):
        self.w("a/b/c.txt")
        r = F.move(self.root, ["a"], "a/b")
        self.assertIn("into itself", r["errors"][0]["error"])
        r = F.copy(self.root, ["a"], "a")
        self.assertIn("into itself", r["errors"][0]["error"])
        self.assertTrue((self.root / "a/b/c.txt").exists())

    def test_already_there_is_skipped(self):
        self.w("a/x.txt")
        r = F.move(self.root, ["a/x.txt"], "a")
        self.assertEqual(r["skipped"][0]["reason"], "already there")

    def test_dest_must_be_a_folder(self):
        self.w("a.txt")
        self.w("f.txt")
        with self.assertRaises(FileOpError):
            F.move(self.root, ["a.txt"], "f.txt")
        with self.assertRaises(FileOpError):
            F.move(self.root, ["a.txt"], "missing")

    def test_conflicts(self):
        self.w("a.txt", "new")
        self.w("b.txt", "newb")
        self.w("d/a.txt", "old")
        self.w("d/b.txt", "oldb")
        r = F.move(self.root, ["a.txt", "b.txt"], "d")
        self.assertEqual(sorted(c["target"] for c in r["conflicts"]), ["d/a.txt", "d/b.txt"])
        self.assertEqual(r["done"], [])
        self.assertTrue((self.root / "a.txt").exists())              # "ask": nothing changed
        r = F.move(self.root, ["a.txt", "b.txt"], "d", decisions={"d/a.txt": "replace", "d/b.txt": "skip"})
        self.assertEqual((self.root / "d/a.txt").read_text(), "new")
        self.assertEqual((self.root / "d/b.txt").read_text(), "oldb")
        self.assertTrue((self.root / "b.txt").exists())
        self.assertEqual(len(r["trashed"]), 1)                       # the replaced one can be restored
        self.assertEqual(F.list_trash(self.root)[0]["path"], "d/a.txt")
        r = F.copy(self.root, ["b.txt"], "d", default="keep_both")
        self.assertEqual(r["done"][0]["to"], "d/b (2).txt")
        r = F.copy(self.root, ["b.txt"], "d", default="replace")
        self.assertEqual((self.root / "d/b.txt").read_text(), "newb")

    def test_two_with_one_name_into_one_folder(self):
        self.w("x/n.txt", "1")
        self.w("y/n.txt", "2")
        (self.root / "d").mkdir()
        r = F.copy(self.root, ["x/n.txt", "y/n.txt"], "d", default="keep_both")
        self.assertEqual(sorted(d["to"] for d in r["done"]), ["d/n (2).txt", "d/n.txt"])

    def test_unknown_default_refused(self):
        with self.assertRaises(FileOpError):
            F.move(self.root, [], "", default="overwrite")
        with self.assertRaises(FileOpError):
            self.w("a.txt")
            self.w("d/a.txt")
            F.move(self.root, ["a.txt"], "d", decisions={"d/a.txt": "nuke"})

    def test_copy_keeps_links_as_links(self):
        self.w("src/real.txt", "r")
        (self.root / "src/link").symlink_to("real.txt")
        (self.root / "dest").mkdir()
        F.copy(self.root, ["src"], "dest")
        self.assertTrue((self.root / "dest/src/link").is_symlink())

    def test_cross_root(self):
        other = Path(self.tmp.name).resolve() / "other"
        other.mkdir()
        self.w("a.txt", "hi")
        r = F.copy(self.root, ["a.txt"], "", dest_root=other)
        self.assertEqual(r["done"][0]["to"], "a.txt")
        self.assertEqual((other / "a.txt").read_text(), "hi")

    def test_duplicate(self):
        self.w("n.txt")
        self.w("d/m")
        r = F.duplicate(self.root, ["n.txt", "d"])
        self.assertEqual(sorted(d["to"] for d in r["done"]), ["d (2)", "n (2).txt"])


class Rename(Base):
    def test_rename(self):
        self.w("a.txt")
        self.assertEqual(F.rename(self.root, "a.txt", "b.txt")["done"][0]["to"], "b.txt")
        with self.assertRaises(FileOpError):
            F.rename(self.root, "b.txt", "x/y")
        self.w("c.txt")
        r = F.rename(self.root, "b.txt", "c.txt")
        self.assertEqual(r["conflicts"][0]["target"], "c.txt")
        r = F.rename(self.root, "b.txt", "c.txt", default="keep_both")
        self.assertEqual(r["done"][0]["to"], "c (2).txt")

    def test_case_only_rename(self):
        self.w("Photo.JPG")
        r = F.rename(self.root, "Photo.JPG", "photo.jpg")
        self.assertEqual(r["done"][0]["to"], "photo.jpg")

    def test_mkdir(self):
        self.assertEqual(F.mkdir(self.root, "a/b")["done"][0]["path"], "a/b")
        with self.assertRaises(FileOpError):
            F.mkdir(self.root, "a/b")
        with self.assertRaises(FileOpError):
            F.mkdir(self.root, ".trash")


class BatchRename(Base):
    def test_names(self):
        items = [("IMG 1.jpg", False), ("IMG 2.jpg", False), ("notes", True)]
        self.assertEqual(F.batch_names(items, find=" ", replace="_"), ["IMG_1.jpg", "IMG_2.jpg", "notes"])
        self.assertEqual(F.batch_names(items, find=r"IMG (\d)", replace=r"p\1", regex=True),
                         ["p1.jpg", "p2.jpg", "notes"])
        self.assertEqual(F.batch_names(items, pattern="photo-{n:03}"), ["photo-001.jpg", "photo-002.jpg", "photo-003"])
        self.assertEqual(F.batch_names(items, pattern="{n}_{name}{ext}", start=7),
                         ["7_IMG 1.jpg", "8_IMG 2.jpg", "9_notes"])

    def test_pattern_fields_are_limited(self):
        for bad in ("{name.__class__}", "{0}", "{}", "{n!r}", "{foo}", "{name:{n}}", "{"):
            with self.assertRaises(FileOpError, msg=bad):
                F.batch_names([("a", False)], pattern=bad)
        with self.assertRaises(FileOpError):
            F.batch_names([("a", False)], find="(", regex=True)
        with self.assertRaises(FileOpError):
            F.batch_names([("a", False)])

    def test_preview_and_problems(self):
        self.w("a.txt")
        self.w("b.txt")
        self.w("taken.txt")
        r = F.batch_rename(self.root, ["a.txt", "b.txt"], pattern="same")
        self.assertEqual([p["problem"] for p in r["preview"]], ["duplicate", "duplicate"])
        r = F.batch_rename(self.root, ["a.txt"], pattern="taken")
        self.assertEqual(r["preview"][0]["problem"], "exists")
        r = F.batch_rename(self.root, ["a.txt"], find="zzz", replace="y")
        self.assertEqual(r["preview"][0]["problem"], "unchanged")
        r = F.batch_rename(self.root, ["a.txt"], find="a.txt", replace="")
        self.assertTrue(r["preview"][0]["problem"].startswith("invalid"))
        self.assertTrue((self.root / "a.txt").exists())                  # a preview changes nothing

    def test_swap_and_chain(self):
        self.w("a.txt", "A")
        self.w("b.txt", "B")
        r = F.batch_rename(self.root, ["a.txt", "b.txt"], find="a", replace="b", preview=False)
        # a -> b while b stays b: b.txt is not renamed away, so a.txt clashes with it
        self.assertEqual(r["conflicts"][0]["target"], "b.txt")
        F.batch_rename(self.root, ["a.txt", "b.txt"], pattern="{n}", start=1, preview=False)
        self.assertEqual((self.root / "1.txt").read_text(), "A")
        self.assertEqual((self.root / "2.txt").read_text(), "B")
        # a chain: 1 -> 2 while 2 -> 3
        r = F.batch_rename(self.root, ["1.txt", "2.txt"], pattern="{n}", start=2, preview=False)
        self.assertEqual(r["conflicts"], [])
        self.assertEqual((self.root / "2.txt").read_text(), "A")
        self.assertEqual((self.root / "3.txt").read_text(), "B")
        # a swap: 3 -> 2 while 2 -> 3
        r = F.batch_rename(self.root, ["3.txt", "2.txt"], pattern="{n}", start=2, preview=False)
        self.assertEqual(r["errors"], [])
        self.assertEqual((self.root / "2.txt").read_text(), "B")
        self.assertEqual((self.root / "3.txt").read_text(), "A")

    def test_folder_with_its_contents(self):
        self.w("my dir/my file.txt", "f")
        r = F.batch_rename(self.root, ["my dir", "my dir/my file.txt"], find=" ", replace="_", preview=False)
        self.assertEqual(r["errors"], [])
        self.assertEqual((self.root / "my_dir/my_file.txt").read_text(), "f")

    def test_outside_clash_keep_both(self):
        self.w("a.txt")
        self.w("b.txt")
        r = F.batch_rename(self.root, ["a.txt"], pattern="b", preview=False, default="keep_both")
        self.assertEqual(r["done"][0]["to"], "b (2).txt")


class Zip(Base):
    def test_zip_paths(self):
        self.w("p/a.txt", "a")
        self.w("p/sub/b.txt", "b")
        (self.root / "p/empty").mkdir()
        self.w("c.jpg", "c")
        out, name = F.zip_paths(self.root, ["p", "c.jpg", "p/a.txt"])
        self.addCleanup(lambda: out.unlink(missing_ok=True))
        self.assertEqual(name, "workspace-2-items.zip")
        with zipfile.ZipFile(out) as zf:
            self.assertEqual(sorted(zf.namelist()), ["c.jpg", "p/a.txt", "p/empty/", "p/sub/b.txt"])
            self.assertEqual(zf.getinfo("c.jpg").compress_type, zipfile.ZIP_STORED)
        out2, name2 = F.zip_paths(self.root, ["p"], out_dir=Path(self.tmp.name))
        self.assertEqual(name2, "p.zip")

    def test_zip_skips_links_out(self):
        outside = Path(self.tmp.name) / "secret.txt"
        outside.write_text("s")
        self.w("d/ok.txt")
        os.symlink(outside, self.root / "d/leak")
        out, _ = F.zip_paths(self.root, ["d"], out_dir=Path(self.tmp.name))
        with zipfile.ZipFile(out) as zf:
            self.assertEqual(zf.namelist(), ["d/ok.txt"])

    def make_zip(self, rel, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in entries.items():
                if isinstance(data, zipfile.ZipInfo):
                    zf.writestr(data, b"x")
                else:
                    zf.writestr(name, data)
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(buf.getvalue())
        return p

    def test_unzip_into_its_own_folder(self):
        self.make_zip("in/arch.zip", {"a.txt": "a", "sub/b.txt": "b"})
        r = F.unzip(self.root, "in/arch.zip")
        self.assertEqual(sorted(d["to"] for d in r["done"]), ["in/arch/a.txt", "in/arch/sub"])
        self.assertEqual((self.root / "in/arch/sub/b.txt").read_text(), "b")
        self.assertFalse(any(p.name.startswith(".ray-unzip") for p in (self.root / "in/arch").iterdir()))

    def test_unzip_conflicts_per_top_entry(self):
        self.make_zip("arch.zip", {"a.txt": "new", "b.txt": "new"})
        self.w("arch/a.txt", "old")
        r = F.unzip(self.root, "arch.zip")
        self.assertEqual([c["target"] for c in r["conflicts"]], ["arch/a.txt"])
        self.assertFalse((self.root / "arch/b.txt").exists())          # nothing changed
        r = F.unzip(self.root, "arch.zip", decisions={"arch/a.txt": "skip"})
        self.assertEqual((self.root / "arch/a.txt").read_text(), "old")
        self.assertEqual((self.root / "arch/b.txt").read_text(), "new")

    def test_unzip_refuses_slip_and_links(self):
        self.make_zip("slip.zip", {"../evil.txt": "e"})
        with self.assertRaises(FileOpError):
            F.unzip(self.root, "slip.zip")
        self.make_zip("abs.zip", {"/etc/evil": "e"})
        with self.assertRaises(FileOpError):
            F.unzip(self.root, "abs.zip")
        link = zipfile.ZipInfo("ln")
        link.external_attr = (0o120777 << 16)
        self.make_zip("link.zip", {"ln": link})
        with self.assertRaises(FileOpError):
            F.unzip(self.root, "link.zip")
        self.assertFalse((Path(self.tmp.name) / "evil.txt").exists())

    def test_unzip_refuses_a_bomb(self):
        self.make_zip("bomb.zip", {"zeros": b"\0" * (4 << 20)})
        with mock.patch.object(F, "UNZIP_FREE_BYTES", 1 << 20):
            with self.assertRaises(FileOpError) as cm:
                F.unzip(self.root, "bomb.zip")
        self.assertIn("zip bomb", str(cm.exception))
        self.assertFalse((self.root / "bomb").exists())

    def test_unzip_not_a_zip(self):
        self.w("fake.zip", "nope")
        with self.assertRaises(FileOpError):
            F.unzip(self.root, "fake.zip")

    def test_unzip_skip_all_leaves_no_folder(self):
        self.make_zip("a.zip", {"x.txt": "1"})
        self.w("d/x.txt")
        F.unzip(self.root, "a.zip", dest="d", default="skip")
        self.make_zip("b.zip", {"x.txt": "1"})
        r = F.unzip(self.root, "b.zip", dest="newdir", default="skip")
        self.assertEqual(len(r["done"]), 1)


if __name__ == "__main__":
    unittest.main()
