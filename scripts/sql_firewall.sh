#!/usr/bin/env bash
# Open or close a firewall rule for this runner's public IP on the mock source SQL server.
# GitHub-hosted runners do not always run on Azure IPs, so "Allow Azure services" is not enough.
# Usage: sql_firewall.sh open|close     Env: SQL_SERVER (FQDN), SQL_RESOURCE_GROUP, RULE_NAME
# Needs: az login as an identity with SQL Server Contributor on that server (Terraform grants it).
set -euo pipefail

ACTION="${1:?open or close}"
SERVER="${SQL_SERVER%%.*}"
RG="${SQL_RESOURCE_GROUP:-rg-s2c-dev}"
RULE="${RULE_NAME:?set RULE_NAME, e.g. gh-run-<run id>}"

case "$ACTION" in
  open)
    IP=$(curl -fsS --retry 3 https://api.ipify.org)
    az sql server firewall-rule create -g "$RG" -s "$SERVER" -n "$RULE" \
      --start-ip-address "$IP" --end-ip-address "$IP" -o none
    echo "firewall rule $RULE opened for the runner"
    ;;
  close)
    az sql server firewall-rule delete -g "$RG" -s "$SERVER" -n "$RULE" -o none
    echo "firewall rule $RULE removed"
    ;;
  *) echo "unknown action: $ACTION" >&2; exit 2 ;;
esac
