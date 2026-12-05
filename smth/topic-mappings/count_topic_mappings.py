#!/usr/bin/env python3
"""Read-only mapping count; upload this file alone, Python standard library only."""
import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

DEFAULT_DATABASE = Path('/var/lib/smth-topic-mappings/mappings.sqlite')


def count_records(path):
    # Keep this utility standalone for servers without the pruning tool installed.
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError('数据库路径不是文件')
    # Read-only mode also prevents a mistyped path from creating an empty database.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as database:
        schema = database.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='mappings'").fetchone()
        columns = {row[1]: row for row in database.execute('PRAGMA table_info(mappings)')}
        if not schema or 'AUTOINCREMENT' not in schema[0].upper() or not {
                'sequence', 'board', 'wapID', 'webID', 'createdAt'}.issubset(columns) or (
                columns['sequence'][2].upper() != 'INTEGER' or columns['sequence'][5] != 1):
            raise ValueError('不是预期的帖子映射数据库，已停止')
        return database.execute('SELECT COUNT(*) FROM mappings').fetchone()[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description='只读查询帖子 ID 映射记录总数。默认数据库：' + str(DEFAULT_DATABASE))
    parser.add_argument('--database', type=Path, default=DEFAULT_DATABASE, help='数据库文件路径')
    args = parser.parse_args(argv)
    try:
        count = count_records(args.database)
        print('当前共有 {} 条帖子 ID 映射记录。'.format(count))
        return 0
    except (OSError, sqlite3.Error, ValueError) as error:
        print('查询失败：' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
