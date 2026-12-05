import concurrent.futures
import hashlib
import hmac
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from report_auth import ReportAuthenticator, AuthenticationError, canonical, parse_keys
from server import Store

KEY = bytes(range(32))  # Public cross-platform test vector, never production credentials.
BODY = b'{"board":"test","wapID":"123456","webID":42}'
NONCE = '000102030405060708090a0b0c0d0e0f'
TIMESTAMP = '1700000000'
SIGNATURE = 'adfa92e1e72409473f3ab52f86ada02c73450915f920c8218aaa6a1ea6737539'


class AuthenticationTests(unittest.TestCase):
    def headers(self, timestamp=TIMESTAMP):
        headers = Message()
        headers['X-SMTH-Key-ID'] = 'test-v1'
        headers['X-SMTH-Timestamp'] = timestamp
        headers['X-SMTH-Nonce'] = NONCE
        headers['X-SMTH-Signature'] = hmac.new(KEY, canonical('test-v1', 'POST', '/api/topic-mappings/report', timestamp, NONCE, BODY), hashlib.sha256).hexdigest()
        return headers

    def test_shared_signature_vector_and_expiry_boundaries(self):
        headers = self.headers()
        self.assertEqual(headers['X-SMTH-Signature'], SIGNATURE)
        for now in [1699999700, 1700000000, 1700000300]:
            ticket = ReportAuthenticator({'test-v1': KEY}, clock=lambda: now).verify(headers, 'POST', '/api/topic-mappings/report', BODY)
            self.assertEqual(ticket.expires_at, 1700000300)
        for now in [1699999699, 1700000301]:
            with self.assertRaises(AuthenticationError):
                ReportAuthenticator({'test-v1': KEY}, clock=lambda: now).verify(headers, 'POST', '/api/topic-mappings/report', BODY)

    def test_body_method_path_key_and_duplicate_headers_are_bound(self):
        auth = ReportAuthenticator({'test-v1': KEY}, clock=lambda: 1700000000)
        for method, path, body in [('GET', '/api/topic-mappings/report', BODY),
                                   ('POST', '/other', BODY), ('POST', '/api/topic-mappings/report', BODY + b' ')]:
            with self.assertRaises(AuthenticationError):
                auth.verify(self.headers(), method, path, body)
        for name, value in [('X-SMTH-Key-ID','other'), ('X-SMTH-Nonce','not-a-nonce'), ('X-SMTH-Signature','0' * 64)]:
            headers = self.headers(); headers.replace_header(name, value)
            with self.assertRaises(AuthenticationError):
                auth.verify(headers, 'POST', '/api/topic-mappings/report', BODY)
        headers = self.headers(); headers['X-SMTH-Key-ID'] = 'test-v1'
        with self.assertRaises(AuthenticationError):
            auth.verify(headers, 'POST', '/api/topic-mappings/report', BODY)

    def test_nonce_claim_survives_restart_and_is_atomic(self):
        ticket = ReportAuthenticator({'test-v1': KEY}, clock=lambda: 1700000000).verify(self.headers(), 'POST', '/api/topic-mappings/report', BODY)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'mappings.sqlite')
            store = Store(path)
            def attempt(_):
                try:
                    store.claim_nonce(ticket)
                    return True
                except AuthenticationError:
                    return False
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(attempt, range(8))), 1)
            with self.assertRaises(AuthenticationError):
                Store(path).claim_nonce(ticket)

    def test_bad_configuration_never_exposes_credentials(self):
        self.assertEqual(parse_keys(None), {})
        self.assertEqual(parse_keys('{"test-v1":"' + KEY.hex() + '"}'), {'test-v1': KEY})
        for value in ['[]', '{"test-v1":"private-invalid-value"}', '{"bad key":"' + KEY.hex() + '"}']:
            with self.assertRaises(ValueError) as error:
                parse_keys(value)
            self.assertEqual(str(error.exception), 'invalid report signing configuration')
