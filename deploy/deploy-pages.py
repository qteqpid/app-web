#!/usr/bin/env python3
"""Publish portfolio pages only; leave downloads and infrastructure untouched."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--site', default='/var/www/qteqpid-apps')
parser.add_argument('--backups', default='/var/backups/qteqpid-apps')
args = parser.parse_args()
repo = Path(__file__).resolve().parent.parent
site = Path(args.site).absolute()
backups = Path(args.backups).absolute()
if not site.is_dir() or site.is_symlink():
    raise SystemExit('Website directory must already exist and must not be a symlink')
if backups.resolve().is_relative_to(site.resolve()):
    raise SystemExit('Backups must be outside the website')
backups.mkdir(parents=True, exist_ok=True)
lock = (backups / '.deploy.lock').open('a')
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    raise SystemExit('Another deployment is running')

files = list(repo.glob('*.html')) + [repo / 'sitemap.xml']
for name in ('browser-time-tracker', 'goodnight-radio', 'mac-desktop-buddy',
             'mini_icons', 'screenshots', 'tools'):
    directory = repo / name
    if not directory.is_dir():
        raise SystemExit('Missing source directory: ' + name)
    files.extend(p for p in directory.rglob('*') if p.is_file())
files = sorted(set(p for p in files if not any(part.startswith('.') for part in p.relative_to(repo).parts)),
               key=lambda p: (p == repo / 'index.html', str(p)))
# Publish this public verification file explicitly; other hidden paths stay excluded.
identity = repo / '.well-known/microsoft-identity-association.json'
if not identity.is_file():
    raise SystemExit('Missing Microsoft identity verification file; add .well-known to sparse checkout')
files.append(identity)
if not (repo / 'index.html').is_file() or not (repo / 'sitemap.xml').is_file():
    raise SystemExit('Missing homepage or sitemap')
for source in files:
    relative = source.relative_to(repo)
    if source.is_symlink() or any(p.is_symlink() for p in source.parents if p != repo and repo in p.parents):
        raise SystemExit('Source symlink: ' + str(relative))
    target = site / relative
    for part in (target, *target.parents):
        if part == site:
            break
        if part.is_symlink():
            raise SystemExit('Destination symlink: ' + str(target))
        if part != target and part.exists() and not part.is_dir():
            raise SystemExit('Destination parent is not a directory: ' + str(part))
    if target.exists() and not target.is_file():
        raise SystemExit('Destination is not a file: ' + str(target))

stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
backup = backups / (stamp + '.tar.gz')
new_files = []
with tarfile.open(backup, 'w:gz') as archive:
    for source in files:
        relative = source.relative_to(repo)
        target = site / relative
        if target.exists():
            archive.add(target, arcname=str(relative), recursive=False)
        else:
            new_files.append(str(relative))
(backups / (stamp + '.new-files.txt')).write_text('\n'.join(new_files))
print('Backup:', backup, flush=True)
try:
    for source in files:
        target = site / source.relative_to(repo)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.deploy-', delete=False) as output:
                temporary = Path(output.name)
                with source.open('rb') as incoming:
                    shutil.copyfileobj(incoming, output)
            temporary.chmod(0o644)
            os.replace(temporary, target)
            temporary = None
            if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
                raise RuntimeError('Checksum mismatch: ' + str(target))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
except Exception:
    print('Deployment incomplete; restore backup and inspect new-files list:', backup)
    raise
print('Published', len(files), 'files. Downloads, other sites and Nginx were not changed.')
