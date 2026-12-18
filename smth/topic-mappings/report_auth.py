"""HMAC protocol only: no SMTH business logic or network access."""
import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass

ENVIRONMENT_KEY = 'SMTH_TOPIC_MAPPING_REPORT_KEYS'
WINDOW = 300
HEADERS = ('X-SMTH-Key-ID', 'X-SMTH-Timestamp', 'X-SMTH-Nonce', 'X-SMTH-Signature')


class AuthenticationError(Exception):
    pass


@dataclass(frozen=True)
class NonceTicket:
    key_id: str
    nonce: str
    expires_at: int
    now: int


def parse_keys(value):
    if not value:
        return {}
    try:
        values = json.loads(value)
        if not isinstance(values, dict) or len(values) > 8:
            raise ValueError()
        result = {}
        for key_id, secret in values.items():
            if not isinstance(key_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', key_id):
                raise ValueError()
            if not isinstance(secret, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', secret):
                raise ValueError()
            result[key_id] = bytes.fromhex(secret)
        return result
    except (ValueError, TypeError):
        # Never include the offending value: it contains credentials.
        raise ValueError('invalid report signing configuration') from None


def canonical(key_id, method, path, timestamp, nonce, body):
    return '\n'.join(('SMTH-MAPPING-HMAC-V1', key_id, method, path, timestamp, nonce,
                      hashlib.sha256(body).hexdigest())).encode('utf-8')


class ReportAuthenticator:
    def __init__(self, keys, clock=time.time):
        self.keys = dict(keys)
        self.clock = clock

    @classmethod
    def from_environment(cls):
        return cls(parse_keys(os.environ.get(ENVIRONMENT_KEY)))

    @property
    def configured(self):
        return bool(self.keys)

    def verify(self, headers, method, path, body, expected_path='/api/topic-mappings/report'):
        if method != 'POST' or path != expected_path:
            raise AuthenticationError()
        values = []
        for name in HEADERS:
            entries = headers.get_all(name, [])
            if len(entries) != 1:
                raise AuthenticationError()
            values.append(entries[0])
        key_id, timestamp, nonce, signature = values
        if not re.fullmatch(r'[1-9][0-9]{9,11}', timestamp) or not re.fullmatch(r'[0-9a-f]{32}', nonce):
            raise AuthenticationError()
        if not re.fullmatch(r'[0-9a-f]{64}', signature):
            raise AuthenticationError()
        key = self.keys.get(key_id)
        now = int(self.clock())
        signed_at = int(timestamp)
        if key is None or abs(signed_at - now) > WINDOW:
            raise AuthenticationError()
        expected = hmac.new(key, canonical(key_id, method, path, timestamp, nonce, body), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise AuthenticationError()
        return NonceTicket(key_id, nonce, signed_at + WINDOW, now)
