"""Shared, append-only WEB/WAP mappings. No SMTH credentials or requests."""
import argparse
from contextlib import contextmanager
import json
import re
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from report_auth import ReportAuthenticator, AuthenticationError

PREFIX = '/api/topic-mappings'
CACHE_PATH = '/api/cache'
CACHE_TTL = 600
WEB_TOP10_KEY = 'web-top10:v1'
WEB_TOP10_MAX_BYTES = 128 * 1024
MAX_ID = 9_007_199_254_740_991


def cache_key(key):
    if not isinstance(key, str) or (key != WEB_TOP10_KEY and
                                   not re.fullmatch(r'board-online:v1:[a-z0-9_.-]{1,64}', key)):
        raise ValueError('invalid cache key')
    return key


def cache_payload(data):
    if not isinstance(data, dict) or set(data) != {'key', 'value', 'ttl'}:
        raise ValueError('invalid fields')
    key = cache_key(data['key'])
    ttl, value = data['ttl'], data['value']
    if type(ttl) is not int or not 1 <= ttl <= CACHE_TTL:
        raise ValueError('invalid ttl')
    if key == WEB_TOP10_KEY:
        validate_web_top10(value)
        return key, value, ttl
    if not isinstance(value, dict) or 'current' not in value or set(value) - {'current', 'peakLabel'}:
        raise ValueError('invalid online stats')
    current, peak = value['current'], value.get('peakLabel')
    if type(current) is not int or not 0 <= current <= 2_147_483_647:
        raise ValueError('invalid count')
    if peak is not None and (not isinstance(peak, str) or not 1 <= len(peak) <= 96 or not peak.isprintable()):
        raise ValueError('invalid peak label')
    return key, value, ttl


def validate_web_top10(value):
    if not isinstance(value, dict) or set(value) != {'topics'}:
        raise ValueError('invalid WEB top ten')
    topics = value['topics']
    if not isinstance(topics, list) or not topics:
        raise ValueError('invalid topic count')
    required = {'board', 'boardTitle', 'id', 'title', 'replyCount', 'hasAttachment'}
    optional_text = {'section': 128, 'author': 64, 'preview': 4096}
    has_ranked_topic = False
    for topic in topics:
        if not isinstance(topic, dict) or required - topic.keys() or topic.keys() - (required | optional_text.keys() | {'createdAt'}):
            raise ValueError('invalid topic fields')
        if not isinstance(topic['board'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', topic['board']):
            raise ValueError('invalid topic board')
        if type(topic['id']) is not int or not 1 <= topic['id'] <= MAX_ID:
            raise ValueError('invalid topic id')
        if type(topic['replyCount']) is not int or not 0 <= topic['replyCount'] <= 2_147_483_647:
            raise ValueError('invalid reply count')
        if type(topic['hasAttachment']) is not bool:
            raise ValueError('invalid attachment flag')
        for field, limit in {'boardTitle': 128, 'title': 512}.items():
            if not isinstance(topic[field], str) or not topic[field].strip() or len(topic[field]) > limit:
                raise ValueError('invalid topic text')
        for field, limit in optional_text.items():
            item = topic.get(field)
            if item is not None and (not isinstance(item, str) or not item.strip() or len(item) > limit):
                raise ValueError('invalid optional topic text')
        created = topic.get('createdAt')
        if created is not None and (type(created) is not int or not 0 < created <= 253_402_300_799_999):
            raise ValueError('invalid timestamp')
        has_ranked_topic |= topic.get('section') is None
    if not has_ranked_topic:
        raise ValueError('missing main ranking')


def identity(board, wap_id=None, web_id=None):
    if not isinstance(board, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}', board):
        raise ValueError('invalid board')
    if wap_id is not None and (not isinstance(wap_id, str) or not re.fullmatch(r'[1-9][0-9]{0,19}|[0-9a-fA-F]{32}', wap_id)):
        raise ValueError('invalid wapID')
    if web_id is not None and (type(web_id) is not int or not 0 < web_id <= MAX_ID):
        raise ValueError('invalid webID')
    return board.lower(), wap_id.lower() if wap_id else None, web_id


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS mappings (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                board TEXT NOT NULL, wapID TEXT NOT NULL, webID INTEGER NOT NULL,
                createdAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(board, wapID), UNIQUE(board, webID))''')
            db.execute('''CREATE TABLE IF NOT EXISTS report_nonces (
                keyID TEXT NOT NULL, nonce TEXT NOT NULL, expiresAt INTEGER NOT NULL,
                PRIMARY KEY(keyID, nonce))''')
            db.execute('CREATE INDEX IF NOT EXISTS report_nonce_expiry ON report_nonces(expiresAt)')

            db.execute('''CREATE TABLE IF NOT EXISTS cache_entries (
                key TEXT PRIMARY KEY, value TEXT NOT NULL, expires_at INTEGER NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS cache_expiry ON cache_entries(expires_at)')

    def cache_get(self, key):
        with self.connect() as db:
            row = db.execute('SELECT value, expires_at FROM cache_entries WHERE key=?', (key,)).fetchone()
        remaining = row['expires_at'] - int(self.clock()) if row else 0
        if remaining <= 0:
            return None, 0
        return json.loads(row['value']), remaining

    def cache_put(self, data):
        key, value, ttl = cache_payload(data)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            now = int(self.clock())
            db.execute('DELETE FROM cache_entries WHERE expires_at <= ?', (now,))
            cursor = db.execute('''
                INSERT INTO cache_entries(key,value,expires_at) VALUES(?,?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, expires_at=excluded.expires_at
            ''', (key, json.dumps(value, ensure_ascii=False, separators=(',', ':')), now + ttl))
            return cursor.rowcount == 1

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def row(value):
        return {k: value[k] for k in ('sequence', 'board', 'wapID', 'webID')}

    def lookup(self, board, wap_id=None, web_id=None):
        board, wap_id, web_id = identity(board, wap_id, web_id)
        if (wap_id is None) == (web_id is None):
            raise ValueError('provide exactly one ID')
        with self.connect() as db:
            row = db.execute('SELECT * FROM mappings WHERE board=? AND ' + ('wapID=?' if wap_id else 'webID=?'),
                             (board, wap_id or web_id)).fetchone()
            return self.row(row) if row else None

    def claim_nonce(self, ticket):
        # Persist replay protection across service restarts; claim before any business write.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM report_nonces WHERE expiresAt < ?', (ticket.now,))
            try:
                db.execute('INSERT INTO report_nonces(keyID,nonce,expiresAt) VALUES(?,?,?)',
                           (ticket.key_id, ticket.nonce, ticket.expires_at))
            except sqlite3.IntegrityError:
                raise AuthenticationError() from None

    def report(self, data):
        # Whitelist fields: clients never send titles, authors, content or cookies.
        if not isinstance(data, dict) or set(data) != {'board', 'wapID', 'webID'}:
            raise ValueError('invalid fields')
        if data['wapID'] is None or data['webID'] is None:
            raise ValueError('missing ID')
        board, wap_id, web_id = identity(data['board'], data['wapID'], data['webID'])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT * FROM mappings WHERE board=? AND (wapID=? OR webID=?)',
                                  (board, wap_id, web_id)).fetchall()
            if existing:
                if len(existing) == 1 and existing[0]['wapID'] == wap_id and existing[0]['webID'] == web_id:
                    return self.row(existing[0])
                raise Conflict()
            cursor = db.execute('INSERT INTO mappings(board,wapID,webID) VALUES(?,?,?)', (board, wap_id, web_id))
            return self.row(db.execute('SELECT * FROM mappings WHERE sequence=?', (cursor.lastrowid,)).fetchone())

    def sync(self, after=None):
        if after is not None and (type(after) is not int or not 0 <= after <= MAX_ID):
            raise ValueError('invalid cursor')
        with self.connect() as db:
            # Read the watermark and batch from one snapshot, including concurrent reports.
            db.execute('BEGIN')
            maximum = db.execute('SELECT COALESCE(MAX(sequence),0) FROM mappings').fetchone()[0]
            reset = after is None or after > maximum
            if reset:
                rows = db.execute('SELECT * FROM mappings ORDER BY sequence DESC LIMIT 10000').fetchall()[::-1]
                cursor, more = maximum, False
            else:
                rows = db.execute('SELECT * FROM mappings WHERE sequence>? ORDER BY sequence LIMIT 1001', (after,)).fetchall()
                more = len(rows) > 1000
                rows = rows[:1000]
                cursor = rows[-1]['sequence'] if rows else after
            return {'items': [self.row(row) for row in rows], 'cursor': cursor, 'hasMore': more, 'reset': reset}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        # Do not log query strings or reported IDs.
        pass

    def respond(self, status, value, cache_control='no-store'):
        body = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache_control)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query, keep_blank_values=True)
        if any(len(values) != 1 for values in query.values()):
            return self.respond(400, {'error': 'duplicate parameter'})
        try:
            if url.path == CACHE_PATH:
                if set(query) != {'key'}:
                    raise ValueError()
                value, remaining = self.server.store.cache_get(cache_key(query['key'][0]))
                if value is None:
                    return self.respond(404, {'hit': False})
                return self.respond(200, {'value': value}, f'private, max-age={remaining}')
            if url.path == PREFIX + '/health':
                return self.respond(200, {'ok': True, 'reportSigningConfigured': self.server.authenticator.configured})
            if url.path == PREFIX + '/sync':
                if set(query) - {'after'}:
                    raise ValueError()
                return self.respond(200, self.server.store.sync(int(query['after'][0]) if 'after' in query else None))
            if url.path == PREFIX + '/lookup':
                if set(query) - {'board', 'wapID', 'webID'}:
                    raise ValueError()
                row = self.server.store.lookup(query.get('board', [''])[0], query.get('wapID', [None])[0],
                    int(query['webID'][0]) if 'webID' in query else None)
                return self.respond(200, {'item': row})
            self.respond(404, {'error': 'not found'})
        except (ValueError, TypeError):
            self.respond(400, {'error': 'invalid request'})
        except sqlite3.Error:
            self.respond(503, {'error': 'temporarily unavailable'})

    def do_POST(self):
        if self.path not in {PREFIX + '/report', CACHE_PATH}:
            self.close_connection = True
            return self.respond(404, {'error': 'not found'})
        if not self.server.authenticator.configured:
            self.close_connection = True
            return self.respond(503, {'error': 'reporting unavailable'})
        try:
            if self.headers.get('Transfer-Encoding') or not self.headers.get('Content-Type', '').startswith('application/json'):
                raise ValueError()
            size = int(self.headers.get('Content-Length', '0'))
            maximum = WEB_TOP10_MAX_BYTES if self.path == CACHE_PATH else 1024
            if not 0 < size <= maximum:
                raise ValueError()
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError()
            expected_path = CACHE_PATH if self.path == CACHE_PATH else PREFIX + '/report'
            ticket = self.server.authenticator.verify(self.headers, 'POST', self.path, body, expected_path=expected_path)
            data = json.loads(body)
            if size > 1024 and (not isinstance(data, dict) or data.get('key') != WEB_TOP10_KEY):
                raise ValueError('request too large')
            self.server.store.claim_nonce(ticket)
            if self.path == CACHE_PATH:
                return self.respond(200, {'stored': self.server.store.cache_put(data)})
            self.respond(200, {'item': self.server.store.report(data)})
        except AuthenticationError:
            self.close_connection = True
            self.respond(401, {'error': 'invalid report signature'})
        except Conflict:
            self.respond(409, {'error': 'mapping conflict'})
        except (ValueError, TypeError, UnicodeError, RecursionError):
            self.close_connection = True
            self.respond(400, {'error': 'invalid request'})
        except sqlite3.Error:
            self.respond(503, {'error': 'temporarily unavailable'})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    authenticator = ReportAuthenticator.from_environment()
    server = Server(('127.0.0.1', args.port), Handler)
    server.authenticator = authenticator
    server.store = Store(args.database)
    server.serve_forever()
