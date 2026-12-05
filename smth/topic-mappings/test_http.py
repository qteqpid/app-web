import json
import hashlib
import hmac
import time
import uuid
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from server import Handler, Server, Store, PREFIX
from report_auth import ReportAuthenticator, canonical


class HTTPTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = Server(('127.0.0.1', 0), Handler)
        self.key = bytes(range(32))
        self.server.authenticator = ReportAuthenticator({'test-v1': self.key})
        self.server.store = Store(str(Path(directory.name) / 'mappings.sqlite'))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}{PREFIX}'

    def request(self, path, body=None, signed=True, extra_headers=None):
        payload = json.dumps(body).encode() if body is not None else None
        headers = {'Content-Type': 'application/json'}
        if payload is not None and signed:
            timestamp, nonce = str(int(time.time())), uuid.uuid4().hex
            signature = hmac.new(self.key, canonical('test-v1', 'POST', PREFIX + path, timestamp, nonce, payload), hashlib.sha256).hexdigest()
            headers.update({'X-SMTH-Key-ID': 'test-v1', 'X-SMTH-Timestamp': timestamp,
                            'X-SMTH-Nonce': nonce, 'X-SMTH-Signature': signature})
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(self.base + path, data=payload, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=2)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_real_transport_round_trip_and_conflict(self):
        mapping = {'board': 'Test', 'wapID': '123', 'webID': 42}
        status, initial = self.request('/sync')
        self.assertEqual(status, 200)
        self.assertEqual(initial['cursor'], 0)
        status, report = self.request('/report', mapping)
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/lookup?board=Test&webID=42')[1], report)
        self.assertEqual(len(self.request('/sync?after=0')[1]['items']), 1)
        self.assertEqual(self.request('/report', dict(mapping, webID=43))[0], 409)
        self.assertEqual(self.request('/lookup?board=Test&wapID=123')[1], report)

    def test_invalid_input_never_writes(self):
        for body in [{}, [], {'board':'test','wapID':None,'webID':42}, {'board':'test','wapID':'1','webID':None}]:
            self.assertEqual(self.request('/report', body)[0], 400)
        for path in ['/lookup?board=Test&webID=-1', '/sync?after=-1', '/lookup?board=Test&webID=42&webID=43']:
            self.assertEqual(self.request(path)[0], 400)
        self.assertEqual(self.request('/sync')[1]['items'], [])

    def test_missing_or_tampered_signature_never_writes(self):
        mapping = {'board': 'Test', 'wapID': '123', 'webID': 42}
        self.assertEqual(self.request('/report', mapping, signed=False)[0], 401)
        self.assertEqual(self.request('/report', mapping, extra_headers={'X-SMTH-Signature': '0' * 64})[0], 401)
        self.assertEqual(self.request('/sync')[1]['items'], [])

    def test_replay_is_rejected_but_fresh_signature_is_idempotent(self):
        mapping = {'board': 'Test', 'wapID': '123', 'webID': 42}
        timestamp, nonce = str(int(time.time())), uuid.uuid4().hex
        payload = json.dumps(mapping).encode()
        signature = hmac.new(self.key, canonical('test-v1', 'POST', PREFIX + '/report', timestamp, nonce, payload), hashlib.sha256).hexdigest()
        headers = {'X-SMTH-Key-ID': 'test-v1', 'X-SMTH-Timestamp': timestamp, 'X-SMTH-Nonce': nonce, 'X-SMTH-Signature': signature}
        self.assertEqual(self.request('/report', mapping, signed=False, extra_headers=headers)[0], 200)
        self.assertEqual(self.request('/report', mapping, signed=False, extra_headers=headers)[0], 401)
        self.assertEqual(self.request('/report', mapping)[0], 200)
        self.assertEqual(len(self.request('/sync')[1]['items']), 1)

    def test_missing_server_key_disables_only_reports(self):
        self.server.authenticator = ReportAuthenticator({})
        self.assertEqual(self.request('/report', {'board':'Test','wapID':'123','webID':42})[0], 503)
        self.assertEqual(self.request('/sync')[0], 200)
        self.assertEqual(self.request('/lookup?board=Test&webID=42')[0], 200)
