#!/usr/bin/env bash
set -euo pipefail

sync_cron() {
  local script_path="$1"
  local schedule="$2"
  local log_file="$3"

  command -v crontab >/dev/null 2>&1 || return 0

  local desired_line="${schedule} ${script_path} >> ${log_file} 2>&1"
  local current_cron
  current_cron="$(crontab -l 2>/dev/null || true)"

  if printf '%s\n' "$current_cron" | grep -Fqx "$desired_line"; then
    return 0
  fi

  local updated_cron
  updated_cron="$(printf '%s\n' "$current_cron" | grep -Fv "$script_path" || true)"
  if [ -n "$updated_cron" ]; then
    printf '%s\n%s\n' "$updated_cron" "$desired_line" | crontab -
  else
    printf '%s\n' "$desired_line" | crontab -
  fi
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Updated crontab schedule to: $schedule"
}

main() {
  local repo="/root/projects/MedPhysRobot"
  local script_path="${repo}/scripts/deploy_medphys_bot.sh"
  local cron_schedule="*/2 * * * *"
  local deploy_log="/var/log/medphys_deploy.log"
  local pip_bin="/root/projects/shared_env/bin/pip"
  local service="medphys_bot"
  local lock_file="/var/lock/medphys_bot_deploy.lock"

  exec 9>"$lock_file"
  flock -n 9 || exit 0

  sync_cron "$script_path" "$cron_schedule" "$deploy_log"

  cd "$repo"

  git fetch origin main --quiet
  local local_sha remote_sha
  local_sha="$(git rev-parse HEAD)"
  remote_sha="$(git rev-parse origin/main)"

  if [ "$local_sha" = "$remote_sha" ]; then
    exit 0
  fi

  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Deploying $local_sha -> $remote_sha"
  local changed
  changed="$(git diff --name-only "$local_sha" "$remote_sha")"

  git pull --ff-only origin main

  if echo "$changed" | grep -qx "requirements.txt"; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] requirements.txt changed — installing dependencies"
    "$pip_bin" install --no-cache-dir -r "$repo/requirements.txt"
  fi

  systemctl restart "$service"
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Restarted $service"
}

main "$@"
