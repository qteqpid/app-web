#!/usr/bin/env python3
"""Manually prune the oldest shared mappings; standard library, no service imports."""
import argparse
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

DEFAULT_DATABASE = Path('/var/lib/smth-topic-mappings/mappings.sqlite')
MAX_COUNT = 9_223_372_036_854_775_807


def positive_count(value):
    try:
        count = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('删除条数必须为正整数') from None
    if not 0 < count <= MAX_COUNT:
        raise argparse.ArgumentTypeError('删除条数必须为正整数，且不超过 SQLite 整数范围')
    return count


def open_database(path, readonly=False, timeout=5):
    # mode=rw prevents a misspelled path from silently creating an empty database.
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError('数据库路径不是文件')
    database = sqlite3.connect(path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'),
                               uri=True, timeout=timeout)
    try:
        schema = database.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='mappings'").fetchone()
        columns = {row[1]: row for row in database.execute('PRAGMA table_info(mappings)')}
        if not schema or 'AUTOINCREMENT' not in schema[0].upper() or not {
                'sequence', 'board', 'wapID', 'webID', 'createdAt'}.issubset(columns) or (
                columns['sequence'][2].upper() != 'INTEGER' or columns['sequence'][5] != 1):
            raise ValueError('不是预期的帖子映射数据库，已停止')
        return database
    except Exception:
        database.close()
        raise


def describe(database, count):
    total = database.execute('SELECT COUNT(*) FROM mappings').fetchone()[0]
    selected = database.execute('''SELECT COUNT(*),MIN(sequence),MAX(sequence) FROM
        (SELECT sequence FROM mappings ORDER BY sequence LIMIT ?)''', (count,)).fetchone()
    return {'before': total, 'selected': selected[0], 'first': selected[1], 'last': selected[2]}


def prune(database, count, dry_run=False):
    if type(count) is not int or not 0 < count <= MAX_COUNT:
        raise ValueError('删除条数必须为正整数')
    if database.in_transaction:
        raise ValueError('清理必须使用独立事务')
    # Choose and delete in the same transaction; reports cannot alter the selection midway.
    with database:
        database.execute('BEGIN' if dry_run else 'BEGIN IMMEDIATE')
        result = describe(database, count)
        if not dry_run:
            deleted = database.execute('''DELETE FROM mappings WHERE sequence IN
                (SELECT sequence FROM mappings ORDER BY sequence LIMIT ?)''', (count,)).rowcount
            if deleted != result['selected']:
                raise RuntimeError('实际删除条数与选择不一致，事务已回滚')
        result['remaining'] = result['before'] - (0 if dry_run else result['selected'])
    # Do not change sqlite_sequence or unexpired report_nonces.
    return result


def compact(database):
    # VACUUM retains explicit sequence values, indexes and AUTOINCREMENT's high watermark.
    database.execute('VACUUM')
    checkpoint = database.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
    return checkpoint[0] == 0


def storage_size(path):
    total = 0
    for candidate in (path, Path(str(path) + '-wal'), Path(str(path) + '-shm')):
        try:
            total += candidate.stat().st_size
        except FileNotFoundError:
            pass
    return total


def main(argv=None):
    parser = argparse.ArgumentParser(description='删除最老的 N 条帖子 ID 映射。默认数据库：' + str(DEFAULT_DATABASE))
    parser.add_argument('count', nargs='?', type=positive_count, help='要删除的最老记录条数；超过现存条数时删除全部')
    parser.add_argument('--database', type=Path, default=DEFAULT_DATABASE, help='数据库文件路径')
    parser.add_argument('--dry-run', action='store_true', help='只预览，不删除或压缩')
    parser.add_argument('--vacuum', action='store_true', help='删除后压缩数据库并回收空闲空间，可能短暂阻塞写入')
    parser.add_argument('--vacuum-only', action='store_true', help='只压缩，不再删除任何记录')
    args = parser.parse_args(argv)
    if args.vacuum_only and (args.count is not None or args.dry_run or args.vacuum):
        parser.error('--vacuum-only 不能与条数、--dry-run 或 --vacuum 同时使用')
    if args.count is None and not args.vacuum_only:
        parser.error('请指定要删除的条数，或使用 --vacuum-only 单独压缩')

    deleted = False
    try:
        args.database = args.database.resolve(strict=True)
        if not args.dry_run and hasattr(os, 'geteuid') and os.geteuid() != args.database.stat().st_uid:
            raise PermissionError('请用数据库所有者账户执行；默认服务使用 sudo -u smth-mappings python3 脚本路径 参数，以免改变数据库日志的归属。')
        size_before = storage_size(args.database)
        with closing(open_database(args.database, readonly=args.dry_run)) as database:
            if not args.vacuum_only:
                result = prune(database, args.count, dry_run=args.dry_run)
                if args.dry_run:
                    print('仅预览：当前 {} 条，预计删除最老的 {} 条，删除后剩余 {} 条。'.format(
                        result['before'], result['selected'], result['before'] - result['selected']))
                    return 0
                deleted = True
                print('已删除最老的 {} 条，剩余 {} 条。'.format(result['selected'], result['remaining']), flush=True)
            if args.vacuum or args.vacuum_only:
                print('正在压缩数据库……', flush=True)
                truncated = compact(database)
                if truncated:
                    print('压缩及 WAL 日志收缩完成。')
                else:
                    print('压缩已完成，WAL 日志仍被其他连接使用，部分磁盘空间需稍后回收。')
            else:
                print('空闲页可被后续写入复用；使用 --vacuum-only 可进一步压缩文件。')
        size_after = storage_size(args.database)
        print('数据库及日志占用：{:.2f} MiB → {:.2f} MiB。'.format(size_before / 1048576, size_after / 1048576))
        return 0
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        if deleted:
            print('删除已提交，后续压缩或统计未完成，请勿重复删除；需要压缩时单独使用 --vacuum-only。', file=sys.stderr)
        else:
            print('操作失败，未提交删除。', file=sys.stderr)
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
