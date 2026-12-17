#!/usr/bin/env bash
# Open or close the lake firewall for this runner's public IP. Needed only when the platform repo
# turns on lake_firewall (repo variable LAKE_FIREWALL = on here). Snowflake and Azure services are
# allowed by the platform's own rules; only this runner's IP is added, and always removed after.
# Usage: lake_firewall.sh open|close     Env: LAKE_ACCOUNT (sts2c<env>)
# Needs: az login as the delivery identity (Storage Account Contributor on that lake, from Terraform).
set -euo pipefail

ACTION="${1:?open or close}"
ACCOUNT="${LAKE_ACCOUNT:?set LAKE_ACCOUNT}"
RG="rg-s2c-${ACCOUNT#sts2c}"
IP=$(curl -fsS --retry 3 https://api.ipify.org)

case "$ACTION" in
  open)
    az storage account network-rule add -g "$RG" --account-name "$ACCOUNT" --ip-address "$IP" -o none
    # A new rule takes a short while to apply; wait until the data plane answers (up to 2 minutes).
    for _ in $(seq 1 12); do
      if az storage container exists --account-name "$ACCOUNT" -n landing --auth-mode login -o none 2>/dev/null; then
        echo "lake firewall opened on $ACCOUNT for this runner"
        exit 0
      fi
      sleep 10
    done
    echo "lake firewall rule added but the lake still refuses this runner" >&2
    exit 1
    ;;
  close)
    az storage account network-rule remove -g "$RG" --account-name "$ACCOUNT" --ip-address "$IP" -o none
    echo "lake firewall closed on $ACCOUNT for this runner"
    ;;
  *) echo "unknown action: $ACTION" >&2; exit 2 ;;
esac
