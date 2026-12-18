#!/usr/bin/env bash
# CrunchCo cloud install — runs INSIDE the SCO image during `docker build`
# (InterSystems Developer Cloud online demo). Same end state as
# ./crunchco/install.sh, but single-container: no compose, no Web Gateway
# container; IRIS's built-in web server on :52773 serves /crunchco.
#
#   1. Start IRIS, wait for the portal on localhost:52773.
#   2. Clear the SuperUser ChangePassword flag shipped in the CE image
#      (Data API Basic auth SuperUser:SYS is rejected 401 without this).
#   3. Install Embedded Python modules + dashboard, compile CrunchCo.REST,
#      create the unauthenticated /crunchco web application.
#   4. Load the 17 contest CSVs (30,938 rows) via the SCO Data API.
#   5. Prove dashboard + KPI/FEFO endpoints answer, then stop IRIS so the
#      loaded databases are baked into the image.
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="http://localhost:52773"

probe() { # probe <url> -> http status or 000
  python3 - "$1" <<'PY'
import sys, urllib.request, urllib.error
try:
    with urllib.request.urlopen(sys.argv[1], timeout=15) as r:
        print(r.status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("000")
PY
}

fetch() { # fetch <url> -> body on stdout, fail on non-200
  python3 - "$1" <<'PY'
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=60) as r:
    sys.stdout.write(r.read().decode("utf-8", "replace"))
PY
}

echo "== Starting IRIS..."
iris start IRIS quietly

echo "== Waiting for portal on $BASE ..."
PORTAL_OK=0
for i in $(seq 1 60); do
  code="$(probe "$BASE/csp/sys/%25CSP.Portal.Home.zen?\$NAMESPACE=SC")"
  echo "portal probe $i -> HTTP $code"
  case "$code" in 200|302|401|403) PORTAL_OK=1; break;; esac
  sleep 10
done
[ "$PORTAL_OK" = "1" ] || { echo "PORTAL FAIL"; exit 1; }

echo "== Fixing SuperUser ChangePassword..."
iris session IRIS -U %SYS <<'EOF'
kill p set p("Password")="SYS" set p("ChangePassword")=0 set p("PasswordNeverExpires")=1 set p("Enabled")=1
set sc=##class(Security.Users).Modify("SuperUser",.p) write "MODIFY SuperUser sc=",sc,!
halt
EOF

echo "== Installing Embedded Python modules + dashboard..."
mkdir -p /usr/irissys/mgr/python /tmp/crunchco-cls/CrunchCo
cp crunchco/iris/crunchco.py /usr/irissys/mgr/python/crunchco.py
cp crunchco/iris/crunchco_iris.py /usr/irissys/mgr/python/crunchco_iris.py
cp crunchco/dashboard.html /usr/irissys/mgr/python/dashboard.html
cp crunchco/iris/CrunchCo/REST.cls /tmp/crunchco-cls/CrunchCo/REST.cls

echo "== Compiling CrunchCo.REST..."
iris session IRIS -U SC <<'EOF'
set sc=$system.OBJ.Load("/tmp/crunchco-cls/CrunchCo/REST.cls","ck")
write "COMPILE sc=",sc,!
write "EMBEDDED-PYTHON health=",##class(CrunchCo.REST).HealthJSON(),!
halt
EOF

echo "== Creating /crunchco web application (unauthenticated, read-only demo)..."
iris session IRIS -U %SYS <<'EOF'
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
halt
EOF

echo "== Loading dataset (17 CSVs, 30,938 rows) via Data API..."
python3 crunchco/load_dataset_api.py \
  --dataset-dir dataset \
  --base-url "$BASE/api/SC/scdata/v1" \
  --report /tmp/load-report.json

echo "== Proving endpoints on the built image..."
fetch "$BASE/crunchco/health" | head -c 300; echo
fetch "$BASE/crunchco/fefo/summary" | grep -o '63.46' | head -1
fetch "$BASE/crunchco/kpi/suppliers" | grep -o '59.6' | head -1
fetch "$BASE/crunchco/humidity/alerts" | head -c 300; echo
fetch "$BASE/crunchco/" | grep -oi 'crunchco' | head -1
echo "ENDPOINTS OK"

touch .cloud-install-ok
echo "== Stopping IRIS (databases bake into the image)..."
iris stop IRIS quietly
echo "CLOUD INSTALL COMPLETE: dashboard at /crunchco/"
