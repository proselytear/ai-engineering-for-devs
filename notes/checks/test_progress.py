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
        packed = json.loads(course.read(path))
        self.assertEqual(sum(map(len, packed.values())), 84)
        self.assertTrue(all(set(files) == {"decision.md", "source.txt", "receipt.json"}
                            for files in packed.values()))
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
        # Walk backwards so each immediate predecessor is still absent.
        for unit in reversed(course.UNITS[19:]):
            course.start(unit)
            self.assertEqual(course.read(course.WORK / unit / "source.txt").strip(), "m18")
        self.write("outro")
        self.assertEqual(course.current("outro")["parent"], "m18")

    def test_pending_origin_survives_transfer_and_blocks_second_valid_parent(self):
        for unit in course.UNITS[:19]:
            self.write(unit)
        course.start("u07", sample=True)
        self.write("u07")
        course.start("u08")
        self.assertIn("по образцу", course.progress("u08"))
        path = course.note("u08")
        text = "".join(f"## {field}\n{field}\n" for field in course.FIELDS)
        path.write_text(text, encoding="utf-8")
        source = path.with_name("source.txt")
        source.write_text("m18\n", encoding="utf-8")
        attempts = self.lab.call_count
        with self.assertRaisesRegex(ValueError, "source.txt"):
            course.start("u08")
        with self.assertRaisesRegex(ValueError, "source.txt"):
            course.check("u08", "record")
        with self.assertRaisesRegex(ValueError, "source.txt"):
            transfer.pack(self.temp / "invalid.json")
        self.assertEqual(self.lab.call_count, attempts)
        self.assertFalse(path.with_name("receipt.json").exists())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            course.status()
        self.assertIn("u08/source.txt", output.getvalue())
        source.write_text("", encoding="utf-8")
        course.start("u08")
        self.assertEqual(course.read(source).strip(), "u07")
        self.assertEqual(course.read(path), text)
        archive = self.temp / "pending.json"
        transfer.pack(archive)
        data = json.loads(course.read(archive))
        data["u08"]["source.txt"] = "m18\n"
        with self.assertRaisesRegex(ValueError, "source.txt"):
            transfer.validate(data)
        with patch.object(course, "WORK", self.temp / "restored"):
            transfer.unpack(archive)
            course.check("u08", "record")
            self.assertTrue(course.current("u08")["example"])
            self.assertFalse(course.note("u08").with_name("opening.json").exists())

    def test_stale_previous_requires_explicit_route_before_writing(self):
        for unit in course.UNITS[:19]:
            self.write(unit)
        course.start("u01")
        with self.assertRaisesRegex(ValueError, "check u01.*--from-m18.*--from-sample"):
            course.start("u02")
        self.assertFalse(course.note("u02").parent.exists())
        self.write("u01")
        with course.note("u01").open("a", encoding="utf-8") as fh:
            fh.write("changed")
        with self.assertRaisesRegex(ValueError, "check u01"):
            course.start("u02")
        self.assertFalse(course.note("u02").parent.exists())
        course.start("u02", from_m18=True)
        self.write("u02")
        self.assertEqual(course.current("u02")["parent"], "m18")
        course.start("u08", from_m18=True)
        with self.assertRaisesRegex(ValueError, "check u08"):
            course.start("outro")
        course.start("outro", sample=True)
        self.assertEqual(course.saved_parent("outro"), "sample")

    def test_legacy_open_note_and_refresh_of_same_parent(self):
        self.write("intro")
        course.start("m01")
        path = course.note("m01")
        path.with_name("opening.json").unlink()
        legacy = course.read(path) + "legacy"
        path.write_text(legacy, encoding="utf-8")
        course.start("m01")
        self.assertEqual(course.read(path), legacy)
        self.assertEqual(course.opening("m01")["parent"], "intro")
        course.check("intro", "mixed")
        self.write("m01")
        self.assertTrue(course.current("m01"))

    def test_pending_sample_flag_and_recovery(self):
        course.start("m11", sample=True)
        self.write("m11")
        course.start("m12")
        anchor = course.note("m12").with_name("opening.json")
        saved = course.read(anchor)
        item = json.loads(saved)
        item["example"] = False
        anchor.write_text(json.dumps(item), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "признак образца"):
            course.start("m12")
        anchor.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "opening.json"):
            course.check("m12", "record")
        anchor.write_text(saved, encoding="utf-8")
        self.write("m12")
        self.assertTrue(course.current("m12")["example"])

    def test_m05_sample_uses_working_app(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            course.start("m05", sample=True)
        self.assertIn("START", output.getvalue())
        self.assertNotIn("restore.py", output.getvalue())

    def test_explicit_m18_avoids_sample_without_rewriting_history(self):
        with self.assertRaises(ValueError):
            course.start("u05", from_m18=True)
        with self.assertRaises(ValueError):
            course.start("m01", from_m18=True)
        for unit in course.UNITS[:19]:
            self.write(unit)
        course.start("u04", sample=True)
        self.write("u04")
        course.start("u05", from_m18=True)
        self.write("u05")
        self.assertEqual(course.current("u05")["parent"], "m18")
        self.assertFalse(course.current("u05")["example"])
        self.write("u06")
        with self.assertRaises(ValueError):
            course.start("u06", from_m18=True)
        self.assertEqual(course.current("u06")["parent"], "u05")
        course.start("u08", sample=True)
        self.write("u08")
        course.start("outro", from_m18=True)
        self.write("outro")
        self.assertEqual(course.current("outro")["parent"], "m18")
        self.assertFalse(course.current("outro")["example"])

    def test_changed_or_lost_source(self):
        self.write("intro")
        self.write("m01")
        self.write("m02")
        source = course.WORK / "m01" / "source.txt"
        source.write_text("sample\n", encoding="utf-8")
        self.assertIsNone(course.current("m01"))
        self.assertIsNone(course.current("m02"))
        with self.assertRaisesRegex(ValueError, "source.txt"):
            course.check("m01", "record")
        source.write_text("", encoding="utf-8")
        course.start("m01")
        self.assertEqual(course.read(source).strip(), "intro")
        self.assertTrue(course.current("m02"))

    def test_corrupt_receipt_does_not_hide_unrelated_progress(self):
        self.write("intro")
        self.write("m01")
        course.start("m11", sample=True)
        self.write("m11")
        receipt = course.WORK / "intro" / "receipt.json"
        for broken in (b"{", b"[]", b'{"unit":"intro"}', b"\xff"):
            receipt.write_bytes(broken)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                course.status()
            self.assertEqual(len(output.getvalue().splitlines()), len(course.UNITS))
            self.assertIn("check intro", output.getvalue())
            self.assertIsNone(course.current("m01"))
            self.assertTrue(course.current("m11"))
        course.check("intro", "record")
        self.assertTrue(course.current("m01"))

    def test_interrupted_recheck_preserves_original_receipt(self):
        self.write("intro")
        previous = course.record("intro")
        with patch.object(Path, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                course.check("intro", "mixed")
        self.assertEqual(course.current("intro"), previous)

    def test_truncated_text_is_reported_at_its_source(self):
        self.write("intro")
        self.write("m01")
        course.note("intro").write_bytes(b"\xd0")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            course.status()
        self.assertEqual(len(output.getvalue().splitlines()), len(course.UNITS))
        self.assertIn("intro/decision.md", output.getvalue())
        self.assertIsNone(course.current("m01"))
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            course.check("intro", "record")

    def test_sample_provenance_must_match_parent(self):
        course.start("m11", sample=True)
        self.write("m11")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.write("m12")
        self.assertIn("по образцу", output.getvalue())
        receipt = course.WORK / "m12" / "receipt.json"
        item = course.record("m12")
        item["example"] = False
        receipt.write_text(json.dumps(item), encoding="utf-8")
        self.assertIsNone(course.current("m12"))
        with self.assertRaisesRegex(ValueError, "квитанцию m12"):
            transfer.pack(self.temp / "false.json")

    def test_doctor_rejects_old_python_before_first_lab(self):
        with patch.object(sys, "version_info", (3, 9)), patch.object(sys, "argv", ["course.py", "doctor"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err:
                course.main()
            self.assertIn("3.11", err.getvalue())
            self.lab.assert_not_called()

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

    def test_transfer_preflight_checks_chain_and_utf8_before_writing(self):
        path = self.temp / "copy.json"
        first = {"source.txt": "start", "decision.md": "first"}
        second = {"source.txt": "intro", "decision.md": "second"}
        for data in ({"m01": second}, {"intro": first, "m01": {**second, "decision.md": "\ud800"}}):
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                transfer.unpack(path)
            self.assertFalse(course.WORK.exists())
        path.write_text(json.dumps({"m01": second, "intro": first}), encoding="utf-8")
        transfer.unpack(path)
        self.assertEqual(course.read(course.note("m01")), "second")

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
