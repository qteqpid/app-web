import contextlib
import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from prune_topic_mappings import open_database, prune, compact, main
from report_auth import NonceTicket
from server import Store


class PruneTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'mappings.sqlite'
        self.store = Store(str(self.path))

    def seed(self, count, board='test'):
        with self.store.connect() as database:
            database.executemany('INSERT INTO mappings(board,wapID,webID) VALUES(?,?,?)',
                                 [(board, str(i), i) for i in range(1, count + 1)])

    def rows(self):
        with self.store.connect() as database:
            return [row[0] for row in database.execute('SELECT sequence FROM mappings ORDER BY sequence')]

    def test_deletes_exactly_oldest_n_and_keeps_remaining_ids(self):
        self.seed(8)
        with contextlib.closing(open_database(self.path)) as database:
            result = prune(database, 3)
        self.assertEqual(result, {'before': 8, 'selected': 3, 'first': 1, 'last': 3, 'remaining': 5})
        self.assertEqual(self.rows(), [4, 5, 6, 7, 8])
        self.assertEqual([row['sequence'] for row in self.store.sync(3)['items']], [4, 5, 6, 7, 8])
        self.assertFalse(self.store.sync(8)['reset'])

    def test_larger_count_clears_all_without_reusing_sequence(self):
        self.seed(4)
        with contextlib.closing(open_database(self.path)) as database:
            result = prune(database, 100)
            self.assertTrue(compact(database))
            self.assertEqual(database.execute("SELECT seq FROM sqlite_sequence WHERE name='mappings'").fetchone()[0], 4)
        self.assertEqual(result['selected'], 4)
        self.assertEqual(self.rows(), [])
        self.assertTrue(self.store.sync(4)['reset'])
        # Existing clients recover through the existing reset path; new reports retain larger IDs.
        new = self.store.report({'board': 'test', 'wapID': '9', 'webID': 9})
        self.assertEqual(new['sequence'], 5)
        self.assertEqual(self.store.sync(4)['items'], [new])

    def test_empty_database_is_a_safe_noop(self):
        with contextlib.closing(open_database(self.path)) as database:
            result = prune(database, 10)
            self.assertTrue(compact(database))
        self.assertEqual(result['selected'], 0)
        self.assertEqual(result['remaining'], 0)

    def test_dry_run_works_readonly_and_changes_no_rows(self):
        self.seed(8)
        with contextlib.closing(open_database(self.path, readonly=True)) as database:
            result = prune(database, 3, dry_run=True)
        self.assertEqual(result['selected'], 3)
        self.assertEqual(result['remaining'], 8)
        self.assertEqual(self.rows(), list(range(1, 9)))

    def test_invalid_counts_never_delete(self):
        self.seed(4)
        with contextlib.closing(open_database(self.path)) as database:
            for count in [0, -1, True, '2', 2**63]:
                with self.assertRaises(ValueError):
                    prune(database, count)
        self.assertEqual(self.rows(), [1, 2, 3, 4])

    def test_missing_or_unrelated_database_is_never_created_or_modified(self):
        missing = self.path.with_name('typo.sqlite')
        with self.assertRaises(FileNotFoundError):
            open_database(missing)
        self.assertFalse(missing.exists())
        other = self.path.with_name('other.sqlite')
        with sqlite3.connect(other) as database:
            database.execute('CREATE TABLE keep (value TEXT)')
            database.execute("INSERT INTO keep VALUES('original')")
        with self.assertRaises(ValueError):
            open_database(other)
        with sqlite3.connect(other) as database:
            self.assertEqual(database.execute('SELECT value FROM keep').fetchone()[0], 'original')

    def test_deletion_failure_rolls_back_the_entire_batch(self):
        self.seed(6)
        with contextlib.closing(open_database(self.path)) as database:
            database.execute("""CREATE TRIGGER fail_delete BEFORE DELETE ON mappings WHEN OLD.sequence=3
                BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
            with self.assertRaises(sqlite3.Error):
                prune(database, 4)
        self.assertEqual(self.rows(), [1, 2, 3, 4, 5, 6])

    def test_write_contention_does_not_partially_delete(self):
        self.seed(4)
        with contextlib.closing(open_database(self.path)) as writer, contextlib.closing(open_database(self.path, timeout=0.01)) as cleaner:
            writer.execute('BEGIN IMMEDIATE')
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    prune(cleaner, 2)
            finally:
                writer.rollback()
        self.assertEqual(self.rows(), [1, 2, 3, 4])

    def test_vacuum_reduces_size_and_keeps_replay_protection_and_indexes(self):
        self.seed(6000, board='x' * 64)
        self.store.claim_nonce(NonceTicket('test-v1', '0' * 32, 2_000_000_000, 1_700_000_000))
        before = self.path.stat().st_size
        with contextlib.closing(open_database(self.path)) as database:
            prune(database, 5900)
            self.assertTrue(compact(database))
            self.assertEqual(database.execute("SELECT seq FROM sqlite_sequence WHERE name='mappings'").fetchone()[0], 6000)
            self.assertEqual(database.execute('SELECT COUNT(*) FROM report_nonces').fetchone()[0], 1)
            self.assertEqual(database.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(len(database.execute('PRAGMA index_list(mappings)').fetchall()), 2)
        self.assertLess(self.path.stat().st_size, before)
        self.assertEqual(len(self.rows()), 100)

    def test_cli_is_standalone_and_supports_preview_then_delete(self):
        self.seed(8)
        script = Path(__file__).with_name('prune_topic_mappings.py')
        with tempfile.TemporaryDirectory() as directory:
            standalone = Path(directory) / script.name
            standalone.write_bytes(script.read_bytes())
            result = subprocess.run([sys.executable, str(standalone), '3', '--database', str(self.path), '--dry-run'],
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('仅预览', result.stdout)
            self.assertEqual(len(self.rows()), 8)
            result = subprocess.run([sys.executable, str(standalone), '3', '--database', str(self.path), '--vacuum'],
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('已删除最老的 3 条', result.stdout)
            self.assertEqual(self.rows(), [4, 5, 6, 7, 8])
            result = subprocess.run([sys.executable, str(standalone), '0', '--database', str(self.path)],
                                    text=True, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(self.rows()), 5)

    def test_failed_compaction_reports_committed_delete_and_can_retry_without_deleting(self):
        self.seed(8)
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), patch('prune_topic_mappings.compact', side_effect=sqlite3.OperationalError('busy')):
            result = main(['3', '--database', str(self.path), '--vacuum'])
        self.assertEqual(result, 1)
        self.assertIn('删除已提交', errors.getvalue())
        self.assertEqual(self.rows(), [4, 5, 6, 7, 8])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--database', str(self.path), '--vacuum-only']), 0)
        self.assertEqual(self.rows(), [4, 5, 6, 7, 8])
