#!/usr/bin/env bash
# CrunchCo wiring: install Embedded Python logic + %CSP.REST dispatch
# into the running SCO container and prove it answers over HTTP.
# Prerequisite: setup-crunchco.sh dataset load already done (or at
# least SCO container up with SuperUser auth fixed).
set -euo pipefail
cd "$(dirname "$0")/.."
CONTAINER="${CONTAINER:-sco-ce-setup-sco-1}"
BASE="${BASE:-http://localhost:52773}"

echo "Installing Embedded Python modules into $CONTAINER..."
docker exec "$CONTAINER" mkdir -p /usr/irissys/mgr/python /tmp/crunchco-cls/CrunchCo
docker cp crunchco/iris/crunchco.py "$CONTAINER:/usr/irissys/mgr/python/crunchco.py"
docker cp crunchco/iris/crunchco_iris.py "$CONTAINER:/usr/irissys/mgr/python/crunchco_iris.py"
docker cp crunchco/dashboard.html "$CONTAINER:/usr/irissys/mgr/python/dashboard.html"
docker cp crunchco/iris/CrunchCo/REST.cls "$CONTAINER:/tmp/crunchco-cls/CrunchCo/REST.cls"

echo "Compiling CrunchCo.REST and creating /crunchco web application..."
docker exec -i "$CONTAINER" iris session IRIS -U SC <<'EOF'
set sc=$system.OBJ.Load("/tmp/crunchco-cls/CrunchCo/REST.cls","ck")
write "COMPILE sc=",sc,!
write "EMBEDDED-PYTHON health=",##class(CrunchCo.REST).HealthJSON(),!
halt
EOF

docker exec -i "$CONTAINER" iris session IRIS -U %SYS <<'EOF'
kill props
set props("NameSpace")="SC"
set props("DispatchClass")="CrunchCo.REST"
set props("AutheEnabled")=64
set props("Enabled")=1
set props("MatchRoles")=":%All"
set props("Description")="CrunchCo Supply Chain Tools (Embedded Python + %CSP.REST)"
set props("Name")="/crunchco"
if ##class(Security.Applications).Exists("/crunchco") set sc=##class(Security.Applications).Modify("/crunchco",.props)
if '##class(Security.Applications).Exists("/crunchco") set sc=##class(Security.Applications).Create("/crunchco",.props)
write "WEBAPP /crunchco sc=",sc,!
set props("Name")="/csp/crunchco"
if ##class(Security.Applications).Exists("/csp/crunchco") set sc=##class(Security.Applications).Modify("/csp/crunchco",.props)
if '##class(Security.Applications).Exists("/csp/crunchco") set sc=##class(Security.Applications).Create("/csp/crunchco",.props)
write "WEBAPP /csp/crunchco sc=",sc,!
halt
EOF

echo "Proving HTTP endpoints on the live instance..."
# The SCO Web Gateway may only route some prefixes; find a working base.
APPBASE=""
for candidate in /crunchco /csp/crunchco; do
  code="$(curl -s --max-time 30 -o /tmp/health.json -w '%{http_code}' "$BASE$candidate/health" || echo 000)"
  echo "probe $candidate/health -> HTTP $code $(head -c 200 /tmp/health.json)"
  if [ "$code" = "200" ]; then APPBASE="$candidate"; break; fi
done
if [ -z "$APPBASE" ]; then
  echo "No working web-app base; gateway response headers:"
  curl -s -i --max-time 30 "$BASE/crunchco/health" | head -20
  echo "WIRING INCOMPLETE"
  exit 1
fi
echo "Working base: $APPBASE"
fail=0
for route in health fefo/summary "fefo/lots?within_days=30&limit=3" \
             kpi/suppliers humidity/alerts "humidity/alerts?rh=82"; do
  echo "--- GET $BASE$APPBASE/$route"
  body="$(curl -s --max-time 30 -w $'\nHTTP %{http_code}' "$BASE$APPBASE/$route")" || body="CURL-FAIL"
  echo "$body" | head -c 900; echo
  case "$body" in *"HTTP 200"*) ;; *) fail=1;; esac
  case "$body" in *'"error"'*) fail=1;; esac
done
echo "--- GET $BASE$APPBASE/ (dashboard)"
curl -s --max-time 30 "$BASE$APPBASE/" | head -c 300; echo
if [ "$fail" != "0" ]; then
  echo "WIRING INCOMPLETE"
  exit 1
fi
echo "WIRING COMPLETE: %CSP.REST + Embedded Python answering on live SCO"
