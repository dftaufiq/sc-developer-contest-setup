#!/usr/bin/env bash
# CrunchCo setup: start SCO (organizer setup.sh), fix SuperUser auth,
# then load the 17 contest CSVs via the Data API (per-record JSON POST).
#
# Auth fix background: the SCO CE image ships SuperUser/_SYSTEM with
# ChangePassword=1, so Basic auth SuperUser:SYS is rejected with 401 by
# the Data API until ChangePassword is cleared inside the container
# (verified 13 Dec 2026).
set -euo pipefail
cd "$(dirname "$0")/.."

./setup.sh

echo "Waiting for SCO portal..."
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
  docker logs sco-ce-setup-sco-1 --tail=100 2>&1 || true
  exit 1
fi

echo "Fixing SuperUser ChangePassword..."
docker exec -i sco-ce-setup-sco-1 iris session IRIS -U %SYS <<'EOF' || true
kill p set p("Password")="SYS" set p("ChangePassword")=0 set p("PasswordNeverExpires")=1 set p("Enabled")=1
set sc=##class(Security.Users).Modify("SuperUser",.p) write "MODIFY SuperUser sc=",sc,!
halt
EOF

echo "Loading dataset (17 CSVs) via Data API..."
LOAD_RC=0
python3 crunchco/load_dataset_api.py \
  --dataset-dir dataset \
  --report crunchco/load-report.json || LOAD_RC=$?

echo "Verifying row counts via SQL..."
VERIFY_RC=0
python3 crunchco/verify_counts.py || VERIFY_RC=$?

echo "Wiring CrunchCo REST + Embedded Python into IRIS..."
WIRE_RC=0
bash crunchco/wire-iris.sh || WIRE_RC=$?

if [ "$LOAD_RC" != "0" ] || [ "$VERIFY_RC" != "0" ] || [ "$WIRE_RC" != "0" ]; then
  echo "SETUP INCOMPLETE load_rc=$LOAD_RC verify_rc=$VERIFY_RC wire_rc=$WIRE_RC"
  exit 1
fi
echo "SETUP COMPLETE: dataset loaded, counts verified, dashboard at http://localhost:52773/crunchco/"
