import contextlib
import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from count_topic_mappings import count_records, main
from prune_topic_mappings import open_database, prune
from server import Store


class CountTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'mappings.sqlite'
        self.store = Store(str(self.path))

    def seed(self, count):
        with self.store.connect() as database:
            database.executemany('INSERT INTO mappings(board,wapID,webID) VALUES(?,?,?)',
                                 [('test', str(i), i) for i in range(1, count + 1)])

    def test_counts_current_records_before_and_after_pruning_not_sequence_or_nonces(self):
        self.seed(8)
        with self.store.connect() as database:
            database.execute("INSERT INTO report_nonces VALUES('test-v1','nonce',2000000000)")
        self.assertEqual(count_records(self.path), 8)
        with contextlib.closing(open_database(self.path)) as database:
            prune(database, 3)
        self.assertEqual(count_records(self.path), 5)
        with self.store.connect() as database:
            self.assertEqual(database.execute('SELECT sequence FROM mappings ORDER BY sequence').fetchall()[0][0], 4)
            self.assertEqual(database.execute("SELECT seq FROM sqlite_sequence WHERE name='mappings'").fetchone()[0], 8)
            self.assertEqual(database.execute('SELECT COUNT(*) FROM report_nonces').fetchone()[0], 1)

    def test_empty_or_fully_pruned_database_returns_zero(self):
        self.assertEqual(count_records(self.path), 0)
        self.seed(4)
        with contextlib.closing(open_database(self.path)) as database:
            prune(database, 4)
        self.assertEqual(count_records(self.path), 0)

    def test_online_count_reads_committed_wal_without_blocking_a_writer(self):
        self.seed(3)
        with self.store.connect() as writer:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("INSERT INTO mappings(board,wapID,webID) VALUES('test','4',4)")
            self.assertEqual(count_records(self.path), 3)
            writer.commit()
            self.assertEqual(count_records(self.path), 4)

    def test_missing_or_unrelated_database_is_not_created_or_modified(self):
        missing = self.path.with_name('missing.sqlite')
        with self.assertRaises(FileNotFoundError):
            count_records(missing)
        self.assertFalse(missing.exists())
        other = self.path.with_name('other.sqlite')
        with sqlite3.connect(other) as database:
            database.execute('CREATE TABLE keep (value TEXT)')
            database.execute("INSERT INTO keep VALUES('original')")
        with self.assertRaises(ValueError):
            count_records(other)
        with sqlite3.connect(other) as database:
            self.assertEqual(database.execute('SELECT value FROM keep').fetchone()[0], 'original')
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(['--database', str(missing)]), 1)
        self.assertIn('查询失败', errors.getvalue())

    def test_cli_runs_in_isolation_with_only_the_count_script(self):
        self.seed(7)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(__file__).with_name('count_topic_mappings.py')
            standalone = Path(directory) / source.name
            standalone.write_bytes(source.read_bytes())
            result = subprocess.run([sys.executable, '-I', str(standalone), '--database', str(self.path)],
                                    cwd=directory, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '当前共有 7 条帖子 ID 映射记录。')
        self.assertEqual(count_records(self.path), 7)
