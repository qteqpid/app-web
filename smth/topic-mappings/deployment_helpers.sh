#!/usr/bin/env bash
# Sourced by install.sh after its deployment state has been captured.

wait_for_mapping_health() {
    local label=$1 url=$2 attempt
    shift 2
    for ((attempt=1; attempt<=20; attempt++)); do
        if curl --fail --silent --show-error --noproxy '*' --connect-timeout 2 --max-time 5 "$@" "$url" \
                > "$work_dir/health.json" 2> "$work_dir/health-error.txt" &&
            python3 - "$work_dir/health.json" <<'PY'
import json, sys
try:
    with open(sys.argv[1]) as source:
        health = json.load(source)
    ready = isinstance(health, dict) and health.get('ok') is True and health.get('reportSigningConfigured') is True
except (OSError, ValueError):
    ready = False
sys.exit(0 if ready else 1)
PY
        then
            printf '%s检查通过。\n' "$label"
            return 0
        fi
        if ((attempt < 20)); then sleep 1; fi
    done
    printf '%s检查失败：%s\n' "$label" "$url" >&2
    cat "$work_dir/health-error.txt" >&2
    echo '健康接口须返回 ok=true 且 reportSigningConfigured=true。' >&2
    return 1
}

rollback_mapping_deployment() {
    local result=$?
    trap - ERR
    # Stop and disable while the installed unit still exists, before restoring files.
    systemctl stop smth-topic-mappings || true
    if [[ $was_enabled -eq 0 ]]; then systemctl disable smth-topic-mappings || true; fi
    for index in "${!paths[@]}"; do
        if [[ -f $backup_dir/$index ]]; then cp -p -- "$backup_dir/$index" "${paths[$index]}"; else rm -f -- "${paths[$index]}"; fi
    done
    systemctl daemon-reload
    if [[ $was_enabled -eq 1 ]]; then systemctl enable smth-topic-mappings || true; fi
    if [[ $was_active -eq 1 ]]; then systemctl restart smth-topic-mappings || true; fi
    if nginx -t; then systemctl reload nginx || true; fi
    echo "部署失败，代码和 Nginx 配置已尝试恢复。备份：$backup_dir"
    exit "$result"
}
