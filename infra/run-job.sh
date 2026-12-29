#!/usr/bin/env bash
# Starts a Container Apps job and waits for its result: run-job.sh <resource group> <job>
set -euo pipefail

execution=$(az containerapp job start -g "$1" -n "$2" --query name -o tsv)
for _ in $(seq 60); do
  status=$(az containerapp job execution show -g "$1" -n "$2" --job-execution-name "$execution" \
    --query properties.status -o tsv)
  case $status in
    Succeeded) echo "$2: succeeded"; exit 0 ;;
    Failed | Degraded | Stopped) echo "$2: $status, see the logs of $execution" >&2; exit 1 ;;
  esac
  sleep 5
done
echo "$2: no result after 5 minutes" >&2
exit 1
