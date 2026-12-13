#!/usr/bin/env bash
# CrunchCo Supply Chain Tools — one-command install for reviewers.
#
#   ./crunchco/install.sh
#
# What it does, from a clean clone:
#   1. Starts SCO Community Edition + Web Gateway (root docker-compose.yml,
#      no extra clones, no Workbench build).
#   2. Waits for the SCO portal on http://localhost:52773.
#   3. Clears the SuperUser ChangePassword flag shipped in the CE image
#      (without this, Data API Basic auth SuperUser:SYS is rejected 401 —
#      verified 13 Dec 2026).
#   4. Loads the 17 contest CSVs (30,938 rows) via the SCO Data API and
#      verifies row counts against SQL COUNT(*) per SC_Data table.
#   5. Installs the Embedded Python logic + %CSP.REST dispatch and proves
#      every endpoint answers over HTTP.
# Result: dashboard at http://localhost:52773/crunchco/
#
# Requires: Docker with Compose v2, Python 3 (stdlib only), curl.
# Stop everything with: docker compose down
set -euo pipefail
cd "$(dirname "$0")/.."
CONTAINER="${CONTAINER:-crunchco-sco}"
export CONTAINER

command -v docker >/dev/null || { echo "Docker is required."; exit 1; }

# The SCO image runs IRIS as "irisowner" and must create /external/dur
# inside the bind-mounted ./external. Docker creates a missing bind
# source as root-owned, so pre-create it world-writable (IRIS data only).
mkdir -p external
chmod 777 external

echo "== Starting SCO Community Edition + Web Gateway"
docker compose up -d

echo "== Waiting for SCO portal..."
PORTAL_OK=0
for i in $(seq 1 40); do
  if curl -sf --max-time 10 -o /dev/null \
      "http://localhost:52773/csp/sys/%25CSP.Portal.Home.zen?\$NAMESPACE=SC"; then
    echo "portal UP after ${i}0s"; PORTAL_OK=1; break
  fi
  sleep 10
done
if [ "$PORTAL_OK" != "1" ]; then
  echo "PORTAL FAIL"
  docker logs "$CONTAINER" --tail=100 2>&1 || true
  exit 1
fi

echo "== Fixing SuperUser ChangePassword..."
docker exec -i "$CONTAINER" iris session IRIS -U %SYS <<'EOF' || true
kill p set p("Password")="SYS" set p("ChangePassword")=0 set p("PasswordNeverExpires")=1 set p("Enabled")=1
set sc=##class(Security.Users).Modify("SuperUser",.p) write "MODIFY SuperUser sc=",sc,!
halt
EOF

echo "== Loading dataset (17 CSVs, 30,938 rows) via Data API..."
python3 crunchco/load_dataset_api.py \
  --dataset-dir dataset \
  --report crunchco/load-report.json

echo "== Verifying row counts via SQL..."
python3 crunchco/verify_counts.py --container "$CONTAINER"

echo "== Wiring CrunchCo REST + Embedded Python into IRIS..."
bash crunchco/wire-iris.sh

echo
echo "INSTALL COMPLETE"
echo "  Dashboard:      http://localhost:52773/crunchco/"
echo "  Health:         http://localhost:52773/crunchco/health"
echo "  SCO Portal:     http://localhost:52773/csp/sys/%25CSP.Portal.Home.zen?\$NAMESPACE=SC"
echo "  Login:          SuperUser / SYS   (namespace SC)"
echo "  Stop:           docker compose down"
