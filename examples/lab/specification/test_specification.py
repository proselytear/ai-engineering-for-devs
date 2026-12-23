import shutil
import tempfile
import unittest
from pathlib import Path

from specification.audit import PRODUCT, ROOT, check


class SpecificationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        for file in ('tasks.md', 'checks.md'):
            shutil.copyfile(ROOT / file, self.directory / file)

    def test_corrected(self):
        self.assertTrue(check()['passed'])

    def test_draft_separates_missing_rows_and_wrong_answers(self):
        report = check(ROOT / 'before')
        self.assertFalse(report['passed'])
        self.assertEqual([(i['case'], i['file'], i['problem']) for i in report['issues']], [
            ('C2', 'tasks.md', 'missing'), ('C2', 'checks.md', 'missing'),
            ('C3', 'tasks.md', 'mismatch'), ('C3', 'checks.md', 'mismatch'),
        ])

    def test_valid_answer_with_duplicate_notification_fails(self):
        path = self.directory / 'checks.md'
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('1 | test_c3_', '2 | test_c3_'), encoding='utf-8')
        issue, = check(self.directory)['issues']
        self.assertEqual(issue['case'], 'C3')
        self.assertEqual(issue['fields'], {'Видимые': dict(actual='2', expected='1')})

    def test_correct_tasks_cannot_hide_missing_verification(self):
        shutil.copyfile(ROOT / 'before' / 'checks.md', self.directory / 'checks.md')
        issues = check(self.directory)['issues']
        self.assertEqual([i['file'] for i in issues], ['checks.md', 'checks.md'])

    def test_removed_implementation_breaks_link(self):
        product = self.directory / 'product'
        (product / 'tests').mkdir(parents=True)
        for path in ('service.py', 'executor.py', 'tests/test_product.py'):
            shutil.copyfile(PRODUCT / path, product / path)
        (product / 'worker.py').write_text('pass\n', encoding='utf-8')
        issue, = check(self.directory, product)['issues']
        self.assertEqual((issue['case'], issue['problem']), ('C1', 'missing_symbol'))

    def test_missing_and_duplicate_rows_fail_closed(self):
        path = self.directory / 'tasks.md'
        lines = path.read_text(encoding='utf-8').splitlines()
        with path.open('a', encoding='utf-8') as stream:
            stream.write(next(line for line in lines if line.startswith('| T1')) + '\n')
        self.assertFalse(check(self.directory)['passed'])
        self.assertFalse(check(self.directory / 'absent')['passed'])


if __name__ == '__main__':
    unittest.main()
