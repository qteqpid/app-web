"""Provision one private report key for both local builds and the manually deployed service."""
import argparse
import json
import os
import secrets
import shlex
import tempfile
from pathlib import Path
from report_auth import ENVIRONMENT_KEY, parse_keys


def read_keys(path):
    lines = [line.strip() for line in path.read_text().splitlines() if line.strip() and not line.lstrip().startswith('#')]
    if len(lines) != 1 or not lines[0].startswith(ENVIRONMENT_KEY + '='):
        raise ValueError('invalid private signing file')
    values = shlex.split(lines[0].split('=', 1)[1])
    if len(values) != 1:
        raise ValueError('invalid private signing file')
    keys = parse_keys(values[0])
    if not keys:
        raise ValueError('empty private signing file')
    return keys


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            os.chmod(temporary, 0o600)
            output.write(text)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def provision(ios, android, canonical_file, export_file):
    if not (ios / 'smth.xcodeproj').is_dir() or not (android / 'app/build.gradle.kts').is_file():
        raise ValueError('expected the iOS and Android project roots')
    keys = read_keys(canonical_file) if canonical_file.exists() else {'smth-v1': secrets.token_bytes(32)}
    if 'smth-v1' not in keys:
        raise ValueError('existing credentials require manual key selection')
    secret = keys['smth-v1'].hex()
    ios_file = ios / 'Config/TopicMapping.local.xcconfig'
    android_file = android / 'topic-mapping.local.properties'
    ios_text = f'SMTH_TOPIC_MAPPING_KEY_ID = smth-v1\nSMTH_TOPIC_MAPPING_SECRET = {secret}\n'
    android_text = f'keyId=smth-v1\nsecret={secret}\n'
    for path, text in [(ios_file, ios_text), (android_file, android_text)]:
        if path.exists() and path.read_text() != text:
            raise ValueError('existing client signing configuration differs; no credentials were overwritten')
    environment = ENVIRONMENT_KEY + "='" + json.dumps({key: value.hex() for key, value in keys.items()}, separators=(',', ':')) + "'\n"
    write_private(canonical_file, environment)
    write_private(ios_file, ios_text)
    write_private(android_file, android_text)
    write_private(export_file, environment)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ios-root', type=Path, required=True)
    parser.add_argument('--android-root', type=Path, required=True)
    parser.add_argument('--export-env', type=Path, required=True)
    args = parser.parse_args()
    try:
        provision(args.ios_root, args.android_root, Path(__file__).parent / '.local/report.env', args.export_env)
    except (OSError, ValueError):
        raise SystemExit('无法准备签名配置：请检查项目路径和已有配置是否一致；未输出任何密钥。')
    print('已准备双端私有构建配置和服务端环境文件；未输出密钥。')
