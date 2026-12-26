import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import course
import transfer


class Progress(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(course, "WORK", self.temp / "first"))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.lab = stack.enter_context(patch.object(course, "lab"))

    def write(self, unit):
        course.start(unit)
        path = course.note(unit)
        text = course.read(path)
        for field in course.FIELDS:
            text = text.replace("## " + field + "\n", f"## {field}\n{unit} {field}\n")
        path.write_text(text, encoding="utf-8")
        course.check(unit, "record")

    def test_linear_and_clean_transfer(self):
        for unit in course.UNITS:
            self.write(unit)
        self.assertEqual(self.lab.call_count, 28)
        self.assertEqual(course.current("outro")["parent"], "u08")
        path = self.temp / "safe.json"
        (course.WORK / "intro" / "secret.txt").write_text("private", encoding="utf-8")
        transfer.pack(path)
        self.assertNotIn("private", course.read(path))
        with self.assertRaises(ValueError):
            transfer.unpack(path)
        with patch.object(course, "WORK", self.temp / "second"):
            transfer.unpack(path)
            self.assertTrue(all(course.current(unit) for unit in course.UNITS))
            self.assertFalse(course.current("outro")["example"])
            with course.note("m07").open("a", encoding="utf-8") as fh:
                fh.write("changed")
            self.assertIsNone(course.current("outro"))
            self.assertTrue(course.current("m06"))

    def test_short_and_independent(self):
        for unit in course.UNITS[:19]:
            self.write(unit)
        for unit in course.UNITS[19:]:
            course.start(unit)
            self.assertEqual(course.read(course.WORK / unit / "source.txt").strip(), "m18")
        self.write("outro")
        self.assertEqual(course.current("outro")["parent"], "m18")

    def test_no_skip_or_false_credit(self):
        with self.assertRaises(ValueError):
            course.start("m02")
        course.start("m02", True)
        with self.assertRaises(ValueError):
            course.check("m02", "record")
        self.write("m02")
        self.write("m03")
        self.assertTrue(course.current("m03")["example"])
        self.assertIsNone(course.current("m01"))

    def test_no_overwrite(self):
        self.write("intro")
        old = course.read(course.note("intro"))
        course.start("intro")
        self.assertEqual(course.read(course.note("intro")), old)
        self.lab.side_effect = ValueError("bad input")
        with self.assertRaises(ValueError):
            self.write("m01")
        self.assertIsNone(course.current("m01"))

    def test_reject_unsafe_transfer(self):
        for files in ({"../outside": "yes"}, {"decision.md": "password=example"}):
            with self.assertRaises(ValueError):
                transfer.validate({"intro": {"source.txt": "start", **files}})

    def test_partial_receipt_does_not_block_second_try(self):
        self.write("intro")
        path = self.temp / "history.json"
        transfer.pack(path)
        data = json.loads(course.read(path))
        damaged = json.loads(data["intro"]["receipt.json"])
        del damaged["example"]
        data["intro"]["receipt.json"] = json.dumps(damaged)
        broken = self.temp / "bad.json"
        broken.write_text(json.dumps(data), encoding="utf-8")
        with patch.object(course, "WORK", self.temp / "second"):
            with self.assertRaises(ValueError):
                transfer.unpack(broken)
            self.assertFalse(course.WORK.exists())
            transfer.unpack(path)
            self.assertTrue(course.current("intro"))


if __name__ == "__main__":
    unittest.main()
