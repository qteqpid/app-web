#!/usr/bin/env bash
set -euo pipefail
if [[ ${EUID} -ne 0 ]]; then echo '请以 root 执行：sudo bash install.sh /tmp/smth-topic-mappings.env'; exit 1; fi
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "$source_dir/deployment_helpers.sh"
for tool in python3 nginx systemctl curl install flock; do command -v "$tool" >/dev/null || { echo "缺少依赖：$tool"; exit 1; }; done
exec 9>/run/lock/smth-topic-mappings-deploy.lock
flock -n 9 || { echo '另一个部署正在执行'; exit 1; }
work_dir=$(mktemp -d)
trap 'rm -rf -- "$work_dir"' EXIT
# Parse data, never source an uploaded file. Normalize it to systemd's environment format.
# Validate before touching the running service or its installed credentials.
credential_file=${1:-/etc/smth-topic-mappings/report.env}
python3 - "$source_dir" "$credential_file" "$work_dir/report.env" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from prepare_signing import read_keys, write_private
from report_auth import ENVIRONMENT_KEY
try:
    keys = read_keys(Path(sys.argv[2]))
    value = json.dumps({key: value.hex() for key, value in keys.items()}, separators=(',', ':'))
    write_private(Path(sys.argv[3]), ENVIRONMENT_KEY + "='" + value + "'\n")
except (OSError, ValueError):
    raise SystemExit('签名配置缺失或无效，请传入正确的私有环境文件；现有服务未修改。')
PY
python3 -m unittest discover -s "$source_dir" -v
nginx -t
nginx -T > "$work_dir/nginx.txt" 2>/dev/null
site_path=$(python3 "$source_dir/configure_nginx.py" "$work_dir/nginx.txt" "$work_dir/site.conf")
# Fail before mutation when the site's HTTPS server cannot be uniquely identified.
backup_dir="/var/backups/smth-topic-mappings/$(date +%Y%m%d-%H%M%S)-$$"
install -d -m 700 "$backup_dir" /etc/smth-topic-mappings
mkdir -p /etc/nginx/snippets /opt/smth-topic-mappings
printf '%s\n' "$site_path" > "$backup_dir/site-path"
paths=("$site_path" /etc/nginx/snippets/smth-topic-mappings.conf /etc/nginx/conf.d/smth-topic-mappings-limits.conf /etc/systemd/system/smth-topic-mappings.service /opt/smth-topic-mappings/server.py /opt/smth-topic-mappings/report_auth.py /etc/smth-topic-mappings/report.env /opt/smth-topic-mappings/prune_topic_mappings.py /opt/smth-topic-mappings/count_topic_mappings.py)
for index in "${!paths[@]}"; do
    if [[ -f ${paths[$index]} ]]; then cp -p -- "${paths[$index]}" "$backup_dir/$index"; fi
done
was_active=0
systemctl is-active --quiet smth-topic-mappings && was_active=1
was_enabled=0
if [[ $(systemctl is-enabled smth-topic-mappings 2>/dev/null || true) == enabled ]]; then was_enabled=1; fi
trap rollback_mapping_deployment ERR
if ! id smth-mappings >/dev/null 2>&1; then useradd --system --no-create-home --shell /usr/sbin/nologin smth-mappings; fi
# Existing database is never deleted or overwritten by deployment.
if [[ -f /var/lib/smth-topic-mappings/mappings.sqlite ]]; then
    python3 - /var/lib/smth-topic-mappings/mappings.sqlite "$backup_dir/mappings.sqlite" <<'PY'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as source, sqlite3.connect(sys.argv[2]) as destination:
    source.backup(destination)
PY
fi
install -m 644 "$source_dir/server.py" /opt/smth-topic-mappings/server.py
install -m 644 "$source_dir/report_auth.py" /opt/smth-topic-mappings/report_auth.py
install -m 644 "$source_dir/prune_topic_mappings.py" /opt/smth-topic-mappings/prune_topic_mappings.py
install -m 644 "$source_dir/count_topic_mappings.py" /opt/smth-topic-mappings/count_topic_mappings.py
install -o root -g root -m 600 "$work_dir/report.env" /etc/smth-topic-mappings/report.env
install -m 644 "$source_dir/smth-topic-mappings.service" /etc/systemd/system/smth-topic-mappings.service
install -m 644 "$source_dir/nginx-location.conf" /etc/nginx/snippets/smth-topic-mappings.conf
install -m 644 "$source_dir/nginx-limits.conf" /etc/nginx/conf.d/smth-topic-mappings-limits.conf
# Preserve the existing site's permissions and other server blocks.
cat "$work_dir/site.conf" > "$site_path"
nginx -t
systemctl daemon-reload
systemctl enable smth-topic-mappings
systemctl restart smth-topic-mappings
wait_for_mapping_health '本机服务' http://127.0.0.1:8766/api/topic-mappings/health
systemctl reload nginx
# reload is asynchronous; tolerate old workers briefly returning the old site's 404.
# Verify local TLS/SNI first, then DNS/public routing, to distinguish failure sources.
wait_for_mapping_health '本机 HTTPS 路由' https://smth.qteqpid.cn/api/topic-mappings/health --resolve smth.qteqpid.cn:443:127.0.0.1
wait_for_mapping_health '公网 HTTPS 路由' https://smth.qteqpid.cn/api/topic-mappings/health
trap - ERR
printf '\n部署成功。数据库：/var/lib/smth-topic-mappings/mappings.sqlite\n备份：%s\n' "$backup_dir"
