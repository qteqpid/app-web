import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from server import Store, Conflict


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(str(Path(self.directory.name) / 'mappings.sqlite'))

    def report(self, wap='123', web=42, board='Test'):
        return self.store.report({'board': board, 'wapID': wap, 'webID': web})

    def test_bidirectional_and_board_scoped(self):
        row = self.report()
        self.assertEqual(row, self.store.lookup('TEST', wap_id='123'))
        self.assertEqual(row, self.store.lookup('test', web_id=42))
        self.assertIsNone(self.store.lookup('other', web_id=42))
        self.report('456', 42, 'Other')

    def test_duplicate_is_idempotent_and_both_conflicts_rejected(self):
        row = self.report()
        self.assertEqual(row, self.report())
        for wap, web in [('123', 43), ('124', 42)]:
            with self.assertRaises(Conflict):
                self.report(wap, web)
        self.assertEqual(self.store.sync()['items'], [row])

    def test_concurrent_reports_never_overwrite(self):
        def attempt(web):
            try:
                return self.report(web=web)
            except Conflict:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(1, 9)))
        self.assertEqual(len([r for r in results if r]), 1)
        self.assertEqual(len(self.store.sync()['items']), 1)

    def test_recent_limit_incremental_pages_and_reset(self):
        with self.store.connect() as db:
            db.executemany('INSERT INTO mappings(board,wapID,webID) VALUES(?,?,?)',
                          [('test', str(i), i) for i in range(1, 10006)])
        initial = self.store.sync()
        self.assertEqual(len(initial['items']), 10000)
        self.assertEqual(initial['items'][0]['sequence'], 6)
        self.assertEqual(initial['cursor'], 10005)
        first = self.store.sync(0)
        self.assertEqual(first['cursor'], 1000)
        self.assertTrue(first['hasMore'])
        last = self.store.sync(10000)
        self.assertEqual(last['cursor'], 10005)
        self.assertFalse(last['hasMore'])
        self.assertEqual(self.store.sync(10005)['items'], [])
        self.assertTrue(self.store.sync(20000)['reset'])

    def test_invalid_or_extra_fields_rejected(self):
        for value in [True, 0, -1, '42', 2**53]:
            with self.assertRaises(ValueError):
                self.report(web=value)
        for value in ['', '../x', '中文']:
            with self.assertRaises(ValueError):
                self.report(board=value)
        with self.assertRaises(ValueError):
            self.store.report({'board': 'test', 'wapID': '123', 'webID': 42, 'title': 'private'})
        with self.assertRaises(ValueError):
            self.store.lookup('test', '123', 42)


if __name__ == '__main__':
    unittest.main()
