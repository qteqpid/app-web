import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.log = self.root / 'commands.jsonl'
        self.unit = self.root / 'service.unit'
        self.code = self.root / 'server.py'
        self.backup = self.root / 'backup'
        self.backup.mkdir()
        self.helper = Path(__file__).with_name('deployment_helpers.sh')
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        DEPLOY_TEST_ROOT=str(self.root), DEPLOY_UNIT=str(self.unit), DEPLOY_LOG=str(self.log))
        self.command('curl', '''import json, os, pathlib, sys
root = pathlib.Path(os.environ['DEPLOY_TEST_ROOT'])
counter = root / 'curl-count'
number = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(number + 1))
cases = json.loads((root / 'cases.json').read_text())
case = cases[min(number, len(cases) - 1)]
with open(os.environ['DEPLOY_LOG'], 'a') as log:
    log.write(json.dumps(['curl'] + sys.argv[1:]) + '\\n')
print(case.get('body', '{}'))
sys.exit(case.get('exit', 0))
''')
        self.command('systemctl', '''import json, os, pathlib, sys
with open(os.environ['DEPLOY_LOG'], 'a') as log:
    log.write(json.dumps(['systemctl'] + sys.argv[1:]) + '\\n')
if sys.argv[1] in ['stop', 'disable', 'enable', 'restart'] and not pathlib.Path(os.environ['DEPLOY_UNIT']).is_file():
    print('unit file missing', file=sys.stderr)
    sys.exit(1)
''')
        self.command('nginx', '''import json, os, sys
with open(os.environ['DEPLOY_LOG'], 'a') as log:
    log.write(json.dumps(['nginx'] + sys.argv[1:]) + '\\n')
''')
        self.command('sleep', 'pass\n')

    def command(self, name, code):
        file = self.bin / name
        file.write_text('#!/usr/bin/env python3\n' + code)
        file.chmod(0o755)

    def run_bash(self, body):
        return subprocess.run(['bash', '-c', 'set -euo pipefail\nsource "$1"\nwork_dir=$2\n' + body,
                               'test', str(self.helper), str(self.work), str(self.backup), str(self.unit), str(self.code)],
                              env=self.env, text=True, capture_output=True, timeout=30)

    def commands(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def health(self, cases, extra=''):
        (self.root / 'cases.json').write_text(json.dumps(cases))
        return self.run_bash("wait_for_mapping_health 'route' https://smth.qteqpid.cn/api/topic-mappings/health " + extra)

    def test_waits_for_startup_and_old_nginx_workers(self):
        result = self.health([{'exit': 7}, {'exit': 22}, {'body': '{"ok":true,"reportSigningConfigured":true}'}],
                             '--resolve smth.qteqpid.cn:443:127.0.0.1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.commands()), 3)
        for command in self.commands():
            self.assertIn('smth.qteqpid.cn:443:127.0.0.1', command)

    def test_http_success_without_signing_configuration_is_not_ready(self):
        result = self.health([{'body': 'not JSON'}, {'body': '{"ok":true,"reportSigningConfigured":false}'},
                              {'body': '{"ok":true,"reportSigningConfigured":true}'}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.commands()), 3)

    def test_persistent_route_failure_is_bounded_and_identifies_target(self):
        result = self.health([{'exit': 22}])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.commands()), 20)
        self.assertIn('https://smth.qteqpid.cn/api/topic-mappings/health', result.stderr)

    def test_first_install_rollback_stops_and_disables_before_removing_unit(self):
        self.unit.write_text('new unit')
        self.code.write_text('new code')
        result = self.run_bash('''backup_dir=$3
paths=("$4" "$5")
was_enabled=0
was_active=0
trap rollback_mapping_deployment ERR
false
''')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('unit file missing', result.stderr)
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.code.exists())
        commands = self.commands()
        self.assertEqual(commands[:2], [['systemctl', 'stop', 'smth-topic-mappings'],
                                        ['systemctl', 'disable', 'smth-topic-mappings']])
        self.assertNotIn(['systemctl', 'restart', 'smth-topic-mappings'], commands)

    def test_upgrade_rollback_preserves_enabled_and_active_states(self):
        for enabled, active in [(1, 1), (1, 0), (0, 1)]:
            with self.subTest(enabled=enabled, active=active):
                self.log.unlink(missing_ok=True)
                self.unit.write_text('new unit')
                self.code.write_text('new code')
                (self.backup / '0').write_text('old unit')
                (self.backup / '1').write_text('old code')
                result = self.run_bash('''backup_dir=$3
paths=("$4" "$5")
was_enabled=''' + str(enabled) + '\nwas_active=' + str(active) + '''
trap rollback_mapping_deployment ERR
false
''')
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('unit file missing', result.stderr)
                self.assertEqual(self.unit.read_text(), 'old unit')
                self.assertEqual(self.code.read_text(), 'old code')
                commands = self.commands()
                self.assertEqual(['systemctl', 'enable', 'smth-topic-mappings'] in commands, bool(enabled))
                self.assertEqual(['systemctl', 'restart', 'smth-topic-mappings'] in commands, bool(active))
