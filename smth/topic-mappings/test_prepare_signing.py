import json
import stat
import tempfile
import unittest
from pathlib import Path
from prepare_signing import provision, read_keys


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ios = self.root / 'ios'
        self.android = self.root / 'android'
        (self.ios / 'smth.xcodeproj').mkdir(parents=True)
        (self.android / 'app').mkdir(parents=True)
        (self.android / 'app/build.gradle.kts').touch()
        self.canonical = self.root / 'private/report.env'
        self.export = self.root / 'export.env'

    def provision(self):
        provision(self.ios, self.android, self.canonical, self.export)

    def test_repeated_provision_keeps_key_and_all_files_private(self):
        self.provision()
        original = read_keys(self.canonical)
        self.assertEqual(len(original['smth-v1']), 32)
        self.provision()
        self.assertEqual(read_keys(self.canonical), original)
        self.assertEqual(read_keys(self.export), original)
        for path in [self.canonical, self.export, self.ios / 'Config/TopicMapping.local.xcconfig', self.android / 'topic-mapping.local.properties']:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertIn(original['smth-v1'].hex(), path.read_text())

    def test_conflict_does_not_overwrite_any_credentials(self):
        self.provision()
        original = self.canonical.read_bytes()
        android_file = self.android / 'topic-mapping.local.properties'
        android_file.write_text('different credentials')
        with self.assertRaises(ValueError):
            self.provision()
        self.assertEqual(self.canonical.read_bytes(), original)
        self.assertEqual(android_file.read_text(), 'different credentials')

    def test_private_file_is_parsed_without_executing_shell(self):
        self.export.write_text('SMTH_TOPIC_MAPPING_REPORT_KEYS=$(touch dangerous)\n')
        with self.assertRaises(ValueError):
            read_keys(self.export)
        self.assertFalse((self.root / 'dangerous').exists())
        self.export.write_text("SMTH_TOPIC_MAPPING_REPORT_KEYS='{}'\n")
        with self.assertRaises(ValueError):
            read_keys(self.export)

    def test_rotation_keeps_existing_server_keys(self):
        self.provision()
        keys = read_keys(self.canonical)
        keys['next-v2'] = bytes(reversed(range(32)))
        self.canonical.write_text("SMTH_TOPIC_MAPPING_REPORT_KEYS='" + json.dumps({key: value.hex() for key, value in keys.items()}) + "'\n")
        self.provision()
        self.assertEqual(read_keys(self.export), keys)
