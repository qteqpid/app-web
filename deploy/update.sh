#!/usr/bin/env bash
# Run on the server: sudo bash /opt/app-web/deploy/update.sh
set -euo pipefail

if (( $# )); then
  echo 'Usage: sudo bash /opt/app-web/deploy/update.sh' >&2
  exit 2
fi
for tool in git python3 flock; do
  command -v "$tool" >/dev/null || { echo "Missing tool: $tool" >&2; exit 1; }
done
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo"
[[ $(git rev-parse --show-toplevel) == "$repo" ]] || { echo 'Not at the app-web repository root' >&2; exit 1; }
exec 9>"$(git rev-parse --git-path app-web-update.lock)"
flock -n 9 || { echo 'Another update is running' >&2; exit 1; }

if [[ -n $(git status --porcelain) ]]; then
  echo 'Repository has local changes. Save them before updating; nothing was deployed.' >&2
  git status --short
  exit 1
fi
if [[ $(git branch --show-current) != main ]]; then
  echo 'Expected main branch; nothing was deployed.' >&2
  exit 1
fi

echo 'Fetching the latest app-web code...'
git pull --ff-only
# The fetched script may itself have changed. Start the deployment only after pull succeeds.
[[ -f deploy/deploy-pages.py ]] || { echo 'Missing deployment script' >&2; exit 1; }
echo "Deploying commit $(git rev-parse --short HEAD)..."
python3 deploy/deploy-pages.py
echo 'Update complete. Downloads are published separately through GitHub Pages.'
