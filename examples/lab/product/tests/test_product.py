import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from product import Gate, Lab


RUN, KEY = 'run-42', 'cancel-7'


class ProductTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / 'ci.sqlite'
        self.lab = Lab(self.path)

    def race(self, paused, first):
        gate = Gate()
        with ThreadPoolExecutor(max_workers=1) as pool:
            second = pool.submit(paused, gate)
            try:
                self.assertTrue(gate.wait())
                result = first()
            finally:
                gate.release()
            return result, second.result(timeout=10)

    def cancellation_first(self, run=RUN, instance='worker-1'):
        return self.race(
            lambda gate: self.lab.start(run, instance=instance, gate=gate),
            lambda: self.lab.client.cancel(run, 'key-' + run),
        )

    def test_c1_cancel_before_claim(self):
        cancelled, attempt = self.cancellation_first()
        self.assertEqual(cancelled['status'], 200)
        self.assertEqual(attempt, dict(rows=0, started=False))
        view = self.lab.snapshot(RUN)
        self.assertEqual(view['state'], 'cancelled')
        self.assertFalse(view['queued'])
        self.assertEqual(view['starts'], [])
        self.assertEqual([len(view[name]) for name in ('events', 'confirmations', 'outbox')],
                         [1, 1, 1])
        self.assertEqual([row['kind'] for row in view['journal']],
                         ['queue.read', 'cancel.request', 'cancel.accepted', 'claim'])
        self.assertEqual(view['journal'][-1]['rows'], 0)
        self.assertTrue(self.lab.snapshot('run-43')['queued'])

    def test_c2_start_before_cancellation(self):
        start, cancel = self.race(
            lambda gate: self.lab.cancel(RUN, KEY, gate=gate),
            lambda: self.lab.start(RUN),
        )
        self.assertEqual(start, dict(rows=1, started=True))
        self.assertEqual(cancel, dict(status=409, error='not_queued'))
        view = self.lab.snapshot(RUN)
        self.assertEqual(view['state'], 'running')
        self.assertFalse(view['queued'])
        self.assertEqual(len(view['starts']), 1)
        self.assertNotEqual(view['starts'][0]['pid'], os.getpid())
        for name in ('events', 'outbox', 'interrupts', 'confirmations', 'notifications'):
            self.assertEqual(view[name], [])
        self.assertIsNone(self.lab.deliver())

    def test_c3_retry_in_new_session(self):
        with self.assertRaises(ConnectionError):
            self.lab.cancel(RUN, KEY, lose_reply=True)
        before = self.lab.snapshot(RUN)
        reopened = Lab(self.path)
        retry = reopened.client.cancel(RUN, KEY)
        self.assertEqual(retry['confirmation_id'], before['confirmations'][0]['confirmation_id'])
        after = reopened.snapshot(RUN)
        for name in ('events', 'outbox', 'confirmations'):
            self.assertEqual(after[name], before[name])
            self.assertEqual(len(after[name]), 1)
        self.assertEqual(reopened.cancel(RUN, 'other')['status'], 409)
        self.assertEqual(reopened.cancel(RUN, KEY, user='peer')['status'], 409)
        self.assertEqual(reopened.cancel('run-43', KEY)['error'], 'key_reused')
        self.assertTrue(reopened.snapshot('run-43')['queued'])

    def test_delivery_lost_ack_deduplicates_at_receiver(self):
        self.lab.client.cancel(RUN, KEY)
        with self.assertRaises(ConnectionError):
            self.lab.deliver(lose_ack=True)
        before = self.lab.snapshot()
        self.assertEqual(before['outbox'][0]['status'], 'pending')
        self.assertEqual(len(before['notifications']), 1)
        self.assertFalse(Lab(self.path).deliver()['added'])
        self.assertIsNone(self.lab.deliver())
        after = self.lab.snapshot()
        self.assertEqual(after['outbox'][0]['status'], 'sent')
        self.assertEqual(len(after['notifications']), 1)
        event_id = after['events'][0]['event_id']
        self.assertEqual([m['event_id'] for m in after['deliveries']], [event_id, event_id])
        self.assertEqual(after['notifications'][0]['event_id'], event_id)

    def test_c3_negative_control_duplicate_outbox(self):
        broken = Lab(self.path, variant='duplicate')
        reply = broken.cancel(RUN, KEY)
        self.assertEqual(broken.cancel(RUN, KEY), reply)
        self.assertTrue(broken.deliver()['added'])
        self.assertFalse(broken.deliver()['added'])
        view = broken.snapshot()
        self.assertEqual(len(view['events']), 1)
        self.assertEqual(len(view['notifications']), 1)
        self.assertEqual(len(view['outbox']), 2)

    def test_c1_negative_control_and_restoration(self):
        self.lab.deploy('worker-2', 'old')
        before = Lab(self.path).inventory()
        self.assertEqual(before, {'worker-1': 'good', 'worker-2': 'old'})
        _, old = self.cancellation_first(instance='worker-2')
        self.assertEqual(old, dict(rows=0, started=True))
        view = self.lab.snapshot()
        self.assertEqual(view['state'], 'cancelled')
        self.assertEqual(len(view['starts']), 1)
        started = view['starts'][0]
        self.assertEqual(started['instance'], 'worker-2')
        self.assertEqual(started['digest'], self.lab.deployments()[-1]['digest'])
        self.assertEqual(started['attempt'], view['journal'][0]['attempt'])
        self.lab.deploy('worker-2', 'good')
        self.assertNotEqual(started['digest'], self.lab.deployments()[-1]['digest'])
        _, fixed = self.cancellation_first('run-43', 'worker-2')
        self.assertEqual(fixed, dict(rows=0, started=False))
        self.assertEqual(self.lab.snapshot('run-43')['starts'], [])
        self.assertEqual(self.lab.snapshot()['starts'], [started])

    def test_identity_rights_and_key_validation(self):
        self.assertEqual(self.lab.read(RUN, caller='agent')['status'], 200)
        self.assertEqual(self.lab.read(RUN, project='other')['status'], 403)
        for identity in (dict(caller='agent'), dict(user='viewer'), dict(project='other'),
                         dict(user='unknown')):
            self.assertEqual(self.lab.cancel(RUN, KEY, **identity)['status'], 403)
        self.assertEqual(self.lab.cancel('missing', KEY)['status'], 404)
        for key in ('', ' ', None, 31, 'k' * 129):
            self.assertEqual(self.lab.cancel(RUN, key)['status'], 400)
        self.assertTrue(self.lab.snapshot()['queued'])
        first = self.lab.client.cancel(RUN, KEY)
        self.lab.set_right('engineer', False)
        self.assertEqual(self.lab.cancel(RUN, KEY), dict(status=403, error='forbidden'))
        self.lab.set_right('engineer', True)
        self.assertEqual(first, self.lab.client.cancel(RUN, KEY))

    def test_rights_revoked_between_request_and_update(self):
        _, result = self.race(
            lambda gate: self.lab.cancel(RUN, KEY, gate=gate),
            lambda: self.lab.set_right('engineer', False),
        )
        self.assertEqual(result['status'], 403)
        self.assertTrue(self.lab.snapshot()['queued'])

    def test_atomicity_on_outbox_failure(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""
                CREATE TRIGGER break_outbox BEFORE INSERT ON outbox
                BEGIN SELECT RAISE(ABORT, 'outbox unavailable'); END;
            """)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'outbox unavailable'):
                self.lab.cancel(RUN, KEY)
            db.execute('DROP TRIGGER break_outbox')
        view = self.lab.snapshot()
        self.assertTrue(view['queued'])
        for name in ('events', 'outbox', 'confirmations'):
            self.assertEqual(view[name], [])
        self.assertNotIn('cancel.accepted', [row['kind'] for row in view['journal']])
        self.assertEqual(self.lab.cancel(RUN, KEY)['status'], 200)

    def test_concurrent_retries_have_a_single_effect(self):
        barrier = threading.Barrier(6, timeout=5)

        def retry(_):
            barrier.wait()
            return self.lab.client.cancel(RUN, KEY)['confirmation_id']

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(len(set(pool.map(retry, range(6)))), 1)
        view = self.lab.snapshot()
        self.assertEqual(len(view['confirmations']), 1)
        self.assertEqual(len(view['events']), 1)
        self.assertEqual(len(view['outbox']), 1)

    def test_two_workers_claim_one_job(self):
        won, lost = self.race(
            lambda gate: self.lab.start(RUN, gate=gate),
            lambda: self.lab.start(RUN, instance='worker-2'),
        )
        self.assertEqual(won, dict(rows=1, started=True))
        self.assertEqual(lost, dict(rows=0, started=False))
        self.assertEqual(len(self.lab.snapshot()['starts']), 1)

    def test_update_order_scope_and_same_revision(self):
        self.lab.enqueue('other-project', project='other', update_no=5, revision='rev-z')
        self.lab.enqueue('other-branch', branch='side', update_no=5, revision='rev-z')
        self.lab.enqueue('other-change', change_id='change-2', update_no=5, revision='rev-z')
        self.assertEqual(self.lab.candidates(), [])
        self.lab.enqueue('rev-c-1', update_no=3, revision='rev-c')
        self.lab.enqueue('rev-c-2', update_no=3, revision='rev-c')
        self.assertEqual(self.lab.candidates(), ['run-42', 'run-43'])
        self.lab.enqueue('late-b', update_no=2, revision='rev-b')
        self.assertEqual(self.lab.candidates(), ['late-b', 'run-42', 'run-43'])
        with self.assertRaises(ValueError):
            self.lab.enqueue('bad', update_no=3, revision='rev-wrong')
        self.assertEqual(self.lab.snapshot()['events'], [])
        self.lab.start(RUN)
        self.assertEqual(self.lab.candidates(), ['late-b', 'run-43'])
        self.assertEqual(self.lab.cancel(RUN, KEY)['status'], 409)

    def test_legacy_client_migration_and_rollback(self):
        path = self.directory / 'legacy.sqlite'
        old = Lab(path, legacy=True)
        self.assertEqual(old.snapshot()['schema'], 1)
        old.start('run-43')
        original = old.legacy_client.read(RUN)
        self.assertEqual(original, dict(status=200, run=RUN, project='demo', state='queued'))
        self.assertEqual(old.cancel(RUN, KEY)['status'], 405)
        self.assertIsNone(old.deliver())
        old.migrate()
        self.assertEqual(old.snapshot()['schema'], 2)
        self.assertEqual(old.legacy_client.read(RUN), original)
        result = old.cancel(RUN, KEY)
        old.rollback()
        reopened = Lab(path)
        self.assertEqual(reopened.snapshot()['api'], 1)
        self.assertEqual(reopened.snapshot()['schema'], 2)
        self.assertEqual(reopened.cancel(RUN, KEY)['status'], 405)
        self.assertEqual(reopened.legacy_client.read(RUN)['state'], 'cancelled')
        self.assertEqual(reopened.legacy_client.read('run-43')['state'], 'running')
        self.assertFalse(reopened.start(RUN)['started'])
        self.assertTrue(reopened.deliver()['added'])
        reopened.migrate()
        self.assertEqual(reopened.cancel(RUN, KEY), result)
        self.assertEqual(len(reopened.snapshot()['events']), 1)

    def test_unrelated_database_left_intact(self):
        foreign = self.directory / 'unrelated.sqlite'
        with closing(sqlite3.connect(foreign)) as db:
            db.execute('CREATE TABLE other(id INTEGER)')
        before = foreign.read_bytes()
        with self.assertRaises(ValueError):
            Lab(foreign)
        self.assertEqual(before, foreign.read_bytes())

    def test_cli_examples(self):
        for case in ('C1', 'C2', 'C3'):
            path = self.directory / (case + '.db')
            raw = subprocess.check_output(
                [sys.executable, '-B', '-m', 'product', '--db', str(path), 'demo', case],
                cwd=Path(__file__).resolve().parents[2], timeout=15
            )
            state = json.loads(raw)['snapshot']['state']
            self.assertEqual(state, 'running' if case == 'C2' else 'cancelled')

    def test_cli_demo_uses_separate_keys_for_different_runs(self):
        for run in ('run-42', 'run-43'):
            raw = subprocess.check_output(
                [sys.executable, '-B', '-m', 'product', '--db', str(self.path),
                 '--run', run, 'demo', 'C1'],
                cwd=Path(__file__).resolve().parents[2], timeout=15
            )
            result = json.loads(raw)
            self.assertEqual(result['cancel']['status'], 200)
            self.assertEqual(result['snapshot']['starts'], [])


if __name__ == '__main__':
    unittest.main()
