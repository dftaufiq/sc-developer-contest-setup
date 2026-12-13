"""Probe SC_Data.Issue on the live SCO instance (issue management target).

Discovers the Issue object's attributes via the scmodel API, then tries
to create one humidity issue through the Data API. Prints every result;
always exits 0 (this is a probe, not a gate).
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request

BASE = "http://localhost:52773"
AUTH = "Basic " + base64.b64encode(b"SuperUser:SYS").decode()


def call(method, path, payload=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Authorization", AUTH)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as resp:
            return resp.status, resp.read().decode()[:2000]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:2000]
    except Exception as exc:  # noqa: BLE001 - probe prints everything
        return None, f"{type(exc).__name__}: {exc}"


def main():
    for path in ("/api/SC/scmodel/v1/objects/Issue",
                 "/api/SC/scdata/v1/issues?limit=1"):
        status, body = call("GET", path)
        print(f"GET {path} -> {status}\n{body}\n---")

    issue = {
        "uid": "HUM-LOC-WARE-001-2026-12-11",
        "type": "warehouse_humidity",
        "status": "open",
        "severity": "critical",
        "locationId": "LOC-WARE-001",
        "summary": "Humidity 82% at Harrisburg warehouse exceeds "
                   "critical threshold 75% RH",
        "description": "CrunchCo humidity alert probe: start "
                       "dehumidification now; quarantine and inspect "
                       "moisture-sensitive lots before picking.",
    }
    for path in ("/api/SC/scdata/v1/issues", "/api/SC/scdata/v1/issue"):
        status, body = call("POST", path, issue)
        print(f"POST {path} -> {status}\n{body}\n---")
        if status and status < 300:
            print("ISSUE POST OK via", path)
            return
    print("ISSUE POST not proven via Data API guesses above")


if __name__ == "__main__":
    main()
