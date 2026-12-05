import tempfile
import unittest
from pathlib import Path
from configure_nginx import INCLUDE, candidate, prepare


class NginxTests(unittest.TestCase):
    def test_only_target_https_server_is_changed_idempotently(self):
        other = 'server { listen 443 ssl; server_name example.test; location / { return 200; } }\n'
        http = 'server { listen 80; server_name smth.qteqpid.cn; return 301 https://$host$request_uri; }\n'
        target = 'server { listen [::]:443 ssl; server_name smth.qteqpid.cn smth.qteqpid.xyz; location / { try_files $uri =404; } }\n'
        result = candidate(other + http + target)
        self.assertTrue(result.startswith(other + http))
        self.assertEqual(result.count(INCLUDE), 1)
        self.assertEqual(candidate(result), result)

    def test_quotes_comments_and_unrelated_hosts_are_ignored(self):
        self.assertIsNone(candidate('server { listen 443; server_name other; # server_name smth.qteqpid.cn;\n }'))
        target = 'server { listen 443 ssl; server_name smth.qteqpid.cn; set $x "{ }"; }'
        self.assertIn(INCLUDE, candidate(target))
        with self.assertRaises(ValueError):
            candidate(target + target)

    def test_dump_resolves_the_actual_source_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main = root / 'nginx.conf'
            site = root / 'site.conf'
            main.write_text('http { include site.conf; }')
            site.write_text('server { listen 443 ssl; server_name smth.qteqpid.cn; }')
            source, result = prepare(f'# configuration file {main}:\nhttp {{}}\n# configuration file {site}:\nserver {{}}')
            self.assertEqual(source, site.resolve())
            self.assertIn(INCLUDE, result)
            self.assertNotIn(INCLUDE, site.read_text())

    def test_certbot_layout_with_listen_after_locations_keeps_http_fallback(self):
        https = '''server {
    server_name smth.qteqpid.cn;
    root /var/www/smth;
    location / { try_files $uri $uri/ =404; }
    location = /events { proxy_pass https://telemetry.qteqpid.xyz; }
    location ~ /\\. { deny all; }
    listen 443 ssl; # managed by Certbot
    ssl_certificate /etc/letsencrypt/live/smth.qteqpid.cn/fullchain.pem; # managed by Certbot
    include /etc/letsencrypt/options-ssl-nginx.conf; # managed by Certbot
}
'''
        http = '''server {
    if ($host = smth.qteqpid.cn) { return 301 https://$host$request_uri; }
    listen 80;
    server_name smth.qteqpid.cn;
    return 404; # managed by Certbot
}
'''
        result = candidate(https + http)
        self.assertTrue(result.endswith(http))
        self.assertEqual(result.count(INCLUDE), 1)
        self.assertIn('location = /events { proxy_pass https://telemetry.qteqpid.xyz; }', result)
        self.assertEqual(candidate(result), result)
