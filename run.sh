#!/usr/bin/env bash
# delphi-miner runner.
#   ./run.sh once      one cycle (dry run unless DELPHI_LIVE=1 in .env and a key is set)
#   ./run.sh loop      a cycle every INTERVAL_MIN minutes until the competition ends (11 Dec 2026 17:00 UTC)
#   ./run.sh check     verify key / terms / limits
# Safety: stops if free disk < MIN_FREE_GB, never prints the key, one instance at a time (flock).
set -euo pipefail
cd "$(dirname "$0")"
INTERVAL_MIN="${INTERVAL_MIN:-60}"
MIN_FREE_GB="${MIN_FREE_GB:-5}"
END_EPOCH=$(date -u -d "2026-12-11T17:00:00Z" +%s)
MAX_PER_CYCLE="${MAX_PER_CYCLE:-3}"
mkdir -p logs state
[ -f .env ] && chmod 600 .env

free_gb() { df -Pk . | awk 'NR==2 {print int($4/1048576)}'; }

cycle() {
  local f; f=$(free_gb)
  if [ "$f" -lt "$MIN_FREE_GB" ]; then
    echo "$(date -u +%FT%TZ) free disk ${f}GB < ${MIN_FREE_GB}GB - stopping" | tee -a logs/runner.log
    exit 3
  fi
  python3 -m delphi_miner cycle --max "$MAX_PER_CYCLE" 2>&1 | tee -a "logs/cycle-$(date -u +%F).log"
}

case "${1:-once}" in
  once)  cycle ;;
  check) python3 -m delphi_miner check ;;
  loop)
    exec 9>state/runner.lock
    flock -n 9 || { echo "another runner is active"; exit 1; }
    while [ "$(date -u +%s)" -lt "$END_EPOCH" ]; do
      cycle || true
      sleep $(( INTERVAL_MIN * 60 ))
    done
    python3 -m delphi_miner sync | tee -a logs/runner.log
    echo "competition window over" | tee -a logs/runner.log ;;
  *) echo "usage: $0 once|loop|check"; exit 2 ;;
esac
