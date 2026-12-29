#!/usr/bin/env bash
set -euo pipefail

main() {
  local repo="/root/projects/MedPhysRobot"
  local pip_bin="/root/projects/shared_env/bin/pip"
  local service="medphys_bot"
  local lock_file="/var/lock/medphys_bot_deploy.lock"

  exec 9>"$lock_file"
  flock -n 9 || exit 0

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
