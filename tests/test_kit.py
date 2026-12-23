"""Check the downloadable kit without model accounts or personal progress."""
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


class Kit(unittest.TestCase):
    def test_links(self):
        pages = [ROOT / f for f in ("README.md", "GIT.md", "reference/README.md", "lab/README.md")]
        pages.extend((ROOT / "tasks").glob("*.md"))
        pages.extend((ROOT / "lab").rglob("*.html"))
        for page in pages:
            if page.suffix == ".html":
                urls = re.findall(r'(?:src|href)="([^"]+)"', page.read_text())
            else:
                prose = re.sub(r"```.*?```", "", page.read_text(), flags=re.S)
                urls = re.findall(r"\]\(([^)\s]+)\)", prose)
            for url in urls:
                target = urlsplit(url)
                if target.scheme or not target.path:
                    continue
                path = (page.parent / unquote(target.path)).resolve()
                self.assertTrue(path.is_relative_to(ROOT) and path.exists(), (page, url))

    def test_handbook_sections(self):
        for module, anchor in (("08", "m08-spec-kit"), ("16", "m16-client")):
            with self.subTest(module=module):
                md = (ROOT / f"tasks/{module}.md").read_text()
                offline = (ROOT / f"lab/guide/{module}.html").read_text()
                self.assertIn(f"](../lab/README.md#{anchor})", md)
                self.assertIn(f'href="../reference.html#{anchor}"', offline)
                online_section = f'<a name="{anchor}"></a>\n\n## М{module}.'
                offline_section = f'<h2 id="{anchor}">М{module}.'
                self.assertEqual((ROOT / "lab/README.md").read_text().count(online_section), 1)
                self.assertEqual((ROOT / "lab/reference.html").read_text().count(offline_section), 1)

    def test_modules(self):
        titles = json.loads((ROOT / "lab/titles.json").read_text())
        self.assertEqual(len(titles), 24)
        readme = (ROOT / "README.md").read_text()
        for i, title in enumerate(titles):
            task = f"tasks/{i:02}.md"
            self.assertIn(f"]({task})", readme)
            self.assertIn(title, (ROOT / task).read_text().splitlines()[0])
            self.assertTrue((ROOT / f"lab/guide/{i:02}.html").is_file())
            if i:
                self.assertTrue((ROOT / f"reference/m{i:02}.py").is_file())

    def test_offline_examples_match_tasks(self):
        for task in sorted((ROOT / "tasks").glob("*.md")):
            with self.subTest(task=task.name):
                offline = ROOT / "lab/guide" / task.with_suffix(".html").name
                blocks = re.findall(r"^```[^\n]*\n(.*?)^```", task.read_text(), re.M | re.S)
                copies = re.findall(r"<pre><code>(.*?)</code></pre>", offline.read_text(), re.S)
                self.assertEqual([s.strip() for s in blocks], [unescape(s).strip() for s in copies])

    def test_final_assignment_references(self):
        for page in (ROOT / "tasks/23.md", ROOT / "lab/guide/23.html"):
            with self.subTest(page=page.name):
                text = page.read_text()
                pattern = r'href="([^"]+)"' if page.suffix == ".html" else r"\]\(([^)]+)\)"
                targets = {(page.parent / url).resolve() for url in re.findall(pattern, text)}
                for path in ("specs/002-pause", "m23.py", "delivery/change_test.py"):
                    example = ROOT / "reference" / path
                    self.assertIn(example, targets)
                    self.assertTrue(example.exists(), example)
                for name in ("spec.md", "plan.md", "tasks.md"):
                    self.assertTrue((ROOT / "reference/specs/002-pause" / name).is_file())

    def test_fresh_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            kit = Path(temp) / "course with spaces"
            project = kit / "project"
            shutil.copytree(ROOT / "lab", kit / "lab")
            shutil.copytree(ROOT / "reference", project, ignore=shutil.ignore_patterns(
                ".git", "var", ".env*", ".venv", "__pycache__", "team.json"))
            shutil.copyfile(ROOT / ".gitignore", kit / ".gitignore")

            def command(*args, cwd=project):
                result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout.strip()

            command("git", "init", "-q", "-b", "main", cwd=kit)
            command("git", "init", "-q", "-b", "main")
            command("git", "add", ".")
            command("git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "Initial queue")
            check = [sys.executable, "-B", "../lab/check.py"]
            command(*check, "M00")
            command(sys.executable, "-B", "setup_ci.py")
            source = "measure/flow.json"
            note = dict(id="M01", source=source, version=sha256((project / source).read_bytes()).hexdigest(),
                        fact="Два запуска могут соответствовать одной ревизии.")
            (project / "var/knowledge.jsonl").write_text(json.dumps(note) + "\n")
            command(*check, "M01")
            command(*check, "M02")
            report = Path(command(*check, "report")).with_suffix(".json")
            self.assertEqual(json.loads(report.read_text())["current"], [0, 1, 2])
            self.assertEqual(command("git", "status", "--porcelain"), "")
            command("git", "check-ignore", "project/", "state/", cwd=kit)
            self.assertEqual(command("git", "status", "--porcelain", "--", "project", "state", cwd=kit), "")


if __name__ == "__main__":
    unittest.main()
