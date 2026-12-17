import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts import package


class PackageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dist = self.root / "dist"
        for name in package.CODE + package.LESSONS + package.REVIEW:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.ROOT / name, target)

    def test_start_replays_without_git_or_answers(self):
        (self.root / ".env").write_text("unused")
        (self.root / "harness/scratch.py").write_text("unused")
        package.build(self.root)
        unpacked = self.root / "student"
        with zipfile.ZipFile(self.dist / "m01-start.zip") as bundle:
            self.assertNotIn(".env", bundle.namelist())
            self.assertNotIn("harness/scratch.py", bundle.namelist())
            self.assertFalse(set(package.REVIEW).intersection(bundle.namelist()))
            check = bundle.read("modules/m01/check.md").decode()
            self.assertIn("m01-review.zip", check)
            self.assertNotIn("](review.md)", check)
            bundle.extractall(unpacked)
        replay = subprocess.run(
            [sys.executable, "-B", "course.py", "replay", "m01", "A"],
            cwd=unpacked, capture_output=True, text=True, timeout=15
        )
        self.assertEqual(replay.returncode, 0, replay.stderr)
        with zipfile.ZipFile(self.dist / "m01-review.zip") as bundle:
            self.assertTrue(set(package.REVIEW).issubset(bundle.namelist()))

    def test_checksums_and_identical_rebuild(self):
        package.build(self.root)
        first = {p.name: p.read_bytes() for p in self.dist.iterdir()}
        manifest = json.loads(first["manifest.json"])
        for line in first["SHA256SUMS"].decode().splitlines():
            sha, name = line.split("  ")
            self.assertEqual(hashlib.sha256(first[name]).hexdigest(), sha)
        for name, metadata in manifest["archives"].items():
            self.assertEqual(hashlib.sha256(first[name]).hexdigest(), metadata["sha256"])
            with zipfile.ZipFile(self.dist / name) as bundle:
                self.assertEqual(set(bundle.namelist()), set(metadata["files"]))
                for path, sha in metadata["files"].items():
                    self.assertEqual(hashlib.sha256(bundle.read(path)).hexdigest(), sha)
        (self.root / "course.py").touch()
        package.build(self.root)
        self.assertEqual(first, {p.name: p.read_bytes() for p in self.dist.iterdir()})

    def test_only_offline_has_media_and_broken_set_does_not_replace_release(self):
        html = self.root / "page.html"
        html.write_text('<video src="media/l01.mp4"></video>')
        for lecture in package.LECTURES:
            (self.root / f"{lecture}.mp4").write_bytes(b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00")
        package.build(self.root, self.root, html)
        with zipfile.ZipFile(self.dist / "m01-offline.zip") as bundle:
            self.assertEqual(bundle.read("index.html"), html.read_bytes())
            for lecture in package.LECTURES:
                self.assertIn(f"media/{lecture}.mp4", bundle.namelist())
                self.assertIn(f"media/{lecture}.vtt", bundle.namelist())
        for name in ("m01-start.zip", "m01-review.zip"):
            with zipfile.ZipFile(self.dist / name) as bundle:
                self.assertNotIn("index.html", bundle.namelist())
                self.assertFalse(any(path.endswith(".mp4") for path in bundle.namelist()))

        previous = (self.dist / "SHA256SUMS").read_bytes()
        (self.root / "l05.mp4").unlink()
        with self.assertRaisesRegex(ValueError, "l05.mp4"):
            package.build(self.root, self.root, html)
        self.assertEqual(previous, (self.dist / "SHA256SUMS").read_bytes())

    def test_missing_local_link_fails(self):
        (self.root / "modules/m01/lab.md").write_text("[lab](missing.md)")
        with self.assertRaisesRegex(ValueError, "missing.md"):
            package.build(self.root)

    def test_recording_must_match_evaluator(self):
        broken = self.root / "modules/m01/data/lost-response/orders.json"
        broken.write_text("[]")
        with self.assertRaisesRegex(ValueError, "orders.json"):
            package.build(self.root)
