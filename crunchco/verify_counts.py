"""Verify SCO row counts via SQL inside the SCO container.

The Data API caps GET list responses at 100 records and exposes no
paging parameter we could discover (offset/skip/page/start all ignored,
13 Dec 2026), so full count verification for large objects goes through
SQL: SELECT COUNT(*) per SC_Data table via `iris session`.

Usage: python3 crunchco/verify_counts.py [--container sco-ce-setup-sco-1]
Exit 1 if any table count differs from the dataset ground truth.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

EXPECTED = {
    "Location": 17, "Carrier": 3, "Supplier": 6, "Customer": 10,
    "Product": 24, "BOM": 39, "ProductInventory": 120,
    "InventoryThreshold": 24, "DemandPlan": 38,
    "PurchaseOrder": 1510, "PurchaseOrderLine": 2974,
    "SupplyShipment": 1777, "SupplyShipmentLine": 2786,
    "SalesOrder": 3620, "SalesOrderLine": 7161,
    "SalesShipment": 4204, "SalesShipmentLine": 6625,
}

OBJECTSCRIPT = r"""
set stmt=##class(%SQL.Statement).%New()
set sc=stmt.%Prepare("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA='SC_Data' ORDER BY TABLE_NAME")
set rs=stmt.%Execute()
while rs.%Next() { write "TABLE ",rs.%Get("TABLE_NAME"),! }
kill stmt,rs
for t="Location","Carrier","Supplier","Customer","Product","BOM","ProductInventory","InventoryThreshold","DemandPlan","PurchaseOrder","PurchaseOrderLine","SupplyShipment","SupplyShipmentLine","SalesOrder","SalesOrderLine","SalesShipment","SalesShipmentLine" {
  set stmt=##class(%SQL.Statement).%New()
  set sc=stmt.%Prepare("SELECT COUNT(*) AS C FROM SC_Data."_t)
  if 'sc { write "COUNT ",t," PREPARE-ERROR ",sc,! continue }
  set rs=stmt.%Execute()
  if rs.%Next() { write "COUNT ",t," ",rs.%Get("C"),! } else { write "COUNT ",t," NO-ROW",! }
  kill stmt,rs
}
halt
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", default="sco-ce-setup-sco-1")
    args = parser.parse_args(argv)
    proc = subprocess.run(
        ["docker", "exec", "-i", args.container,
         "iris", "session", "IRIS", "-U", "SC"],
        input=OBJECTSCRIPT, capture_output=True, text=True, timeout=300)
    print(proc.stdout)
    if proc.returncode != 0:
        print(f"iris session failed rc={proc.returncode}: "
              f"{proc.stderr[:500]}", file=sys.stderr)
        return 1
    counts = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) == 3 and parts[0] == "COUNT" and parts[2].isdigit():
            counts[parts[1]] = int(parts[2])
    ok = True
    total = 0
    for table, expected in EXPECTED.items():
        actual = counts.get(table)
        total += actual or 0
        status = "OK" if actual == expected else "MISMATCH"
        if actual != expected:
            ok = False
        print(f"{table}: sql_count={actual} expected={expected} {status}")
    print(f"SQL TOTAL {total}/{sum(EXPECTED.values())} "
          f"{'ALL OK' if ok else 'MISMATCH'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
