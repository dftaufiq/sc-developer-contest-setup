"""Load the 17 contest CSVs into a live SCO instance via the Data API.

Path proven 13 Dec 2026: POST JSON per record to
``/api/SC/scdata/v1/{object}`` (Basic SuperUser:SYS after the
ChangePassword=0 fix). Bulk Upload's item schema never verified, so this
script is the reproducible setup path for reviewers.

Behaviour:
  * Objects load in dependency order (master data first, lines last).
  * First probes whether the endpoint accepts a JSON array (batch). If a
    2-record array POST creates both records, batch mode is used for the
    rest; otherwise per-record POSTs with a thread pool.
  * API path per object is auto-discovered from candidates (GET probe),
    because e.g. the BOM object's path was never confirmed live.
  * After loading, GETs every object and compares counts against the
    CSV row counts. Failures are reported explicitly (uid, HTTP status,
    response excerpt) -- never silently skipped.
  * Writes a JSON report; exit code 1 if any record failed or any count
    mismatches.

Usage:
    python3 load_dataset_api.py [--dataset-dir dataset]
        [--base-url http://localhost:52773/api/SC/scdata/v1]
        [--user SuperUser] [--password SYS] [--workers 16]
        [--report load-report.json]
"""

from __future__ import annotations

import argparse
import base64
import csv
import http.client
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Mapping: CSV file -> (path candidates, {csv_header: (sco_attr, kind)})
# kind: str | num | int | bool | date | coord (coord expands to
# coordinates + latitude + longitude)
# Attribute names verified live 13 Dec 2026 via
# GET /api/SC/scmodel/v1/objects/{Object}.
# ---------------------------------------------------------------------------

def _shipment_map(owner_csv, owner_attr):
    return {
        "ID": ("uid", "str"), owner_csv: (owner_attr, "str"),
        "Status": ("status", "str"), "CarrierID": ("carrierId", "str"),
        "OriginId": ("originLocationId", "str"),
        "DestinationId": ("destinationLocationId", "str"),
        "ShipDate": ("actualShipDate", "date"),
        "ETA": ("estimatedTimeOfArrival", "date"),
        "DeliveryDate": ("deliveredDateTime", "date"),
        "RequestedDeliveryDate": ("requestedTimeOfArrival", "date"),
        "CommittedDeliveryDate": ("committedTimeOfArrival", "date"),
        "TransportMode": ("transportMode", "str"),
        "LatestCoordinate": ("latestCoordinate", "coord_str"),
    }


def _order_map(owner_csv, owner_attr, with_type):
    m = {
        "ID": ("uid", "str"), owner_csv: (owner_attr, "str"),
        "Status": ("orderStatus", "str"),
        "PlacedDate": ("orderPlacedDate", "date"),
        "ShipTo": ("shipToLocationId", "str"),
        "OrderValue": ("orderValue", "num"),
        "ValueCurrency": ("orderCurrency", "str"),
        "RequestShipDate": ("requestedShipDate", "date"),
        "RequestedDeliveryDate": ("requestedDeliveryDate", "date"),
        "CommittedShipDate": ("committedShipDate", "date"),
        "CommittedDeliveryDate": ("committedDeliveryDate", "date"),
    }
    if with_type:
        m["Type"] = ("type", "str")
    return m


def _order_line_map(order_attr):
    return {
        "ID": ("uid", "str"), "OrderId": (order_attr, "str"),
        "lineNumber": ("lineNumber", "str"),
        "ProductId": ("productId", "str"),
        "Quantity": ("quantity", "num"), "UoM": ("unitOfMeasure", "str"),
        "Status": ("status", "str"), "Value": ("value", "num"),
        "Currency": ("valueCurrency", "str"),
    }


def _shipment_line_map(shipment_attr, order_attr, order_line_attr):
    return {
        "ID": ("uid", "str"), "ShipmentId": (shipment_attr, "str"),
        "lineNumber": ("lineNumber", "str"),
        "OrderLineId": (order_line_attr, "str"),
        "OrderId": (order_attr, "str"),
        "OrderLineNumber": ("purchaseOrderLineNumber"
                            if order_attr == "purchaseOrderId"
                            else "salesOrderLineNumber", "str"),
        "ProductId": ("productId", "str"),
        "Quantity": ("quantityShipped", "num"),
        "UoM": ("unitOfMeasure", "str"),
    }


OBJECTS = [
    ("locations.csv", ["locations"], {
        "ID": ("uid", "str"), "Name": ("name", "str"),
        "Type": ("type", "str"), "Status": ("status", "str"),
        "Street": ("street", "str"), "City": ("city", "str"),
        "State": ("stateProvince", "str"), "Country": ("country", "str"),
        "Zip": ("postalCode", "str"), "Coordinates": ("coordinates", "coord"),
    }),
    ("carriers.csv", ["carriers"], {
        "ID": ("uid", "str"), "Name": ("name", "str"),
        "Type": ("type", "str"), "Status": ("status", "str"),
    }),
    ("suppliers.csv", ["suppliers"], {
        "ID": ("uid", "str"), "Name": ("name", "str"),
        "Type": ("type", "str"), "Status": ("status", "str"),
        "PrimaryLocation": ("primaryLocationId", "str"),
    }),
    ("customers.csv", ["customers"], {
        "ID": ("uid", "str"), "Name": ("name", "str"),
        "Type": ("type", "str"), "Status": ("status", "str"),
        "PrimaryLocation": ("primaryLocationId", "str"),
    }),
    ("products.csv", ["products"], {
        # ImageUrl has no SCO attribute (and contains "USD") -> dropped.
        "ID": ("uid", "str"), "Name": ("name", "str"),
        "Type": ("type", "str"), "Brand": ("productBrand", "str"),
        "Category": ("productCategory", "str"),
        "Family": ("productFamily", "str"),
    }),
    ("BOM.csv", ["billofmaterials", "boms", "bom"], {
        "bomid": ("uid", "str"), "ProductId": ("productId", "str"),
        "ItemId": ("itemId", "str"),
        "Parent Item Id": ("parentItemId", "str"),
        "Quantity": ("quantity", "num"),
        "Unit of Measure": ("unitOfMeasure", "str"),
        "Is Alternate": ("isAlternate", "bool"),
        "SubstituteFor": ("substituteFor", "str"),
    }),
    ("productInventory.csv", ["productinventories"], {
        "id": ("uid", "str"), "LocationId": ("siteLocationId", "str"),
        "ProductId": ("productId", "str"),
        "Quantity": ("quantity", "num"), "UoM": ("quantityUom", "str"),
        "ExpirationDate": ("expirationDate", "date"),
    }),
    ("inventoryThresholds.csv", ["inventorythresholds"], {
        "id": ("uid", "str"), "LocationId": ("siteLocationId", "str"),
        "ProductId": ("productId", "str"),
        "UpperThreshold": ("quantityUpperThreshold", "num"),
        "LowerThreshold": ("quantityLowerThreshold", "num"),
    }),
    ("demandPlan.csv", ["demandplans"], {
        "ID": ("uid", "str"), "Product": ("productId", "str"),
        "Location": ("locationId", "str"),
        "StartDate": ("startDate", "date"),
        "PeriodLength": ("timeFrameDays", "int"),
        "Quantity": ("quantity", "num"),
        "QuantityUOM": ("quantityUom", "str"),
    }),
    ("purchaseOrders.csv", ["purchaseorders"],
     _order_map("SupplierId", "supplierId", with_type=False)),
    ("purchaseOrderLines.csv", ["purchaseorderlines"],
     _order_line_map("purchaseOrderId")),
    ("supplyShipments.csv", ["supplyshipments"],
     _shipment_map("SupplierId", "supplierId")),
    ("supplyShipmentLines.csv", ["supplyshipmentlines"],
     _shipment_line_map("supplyShipmentId", "purchaseOrderId",
                        "purchaseOrderLineId")),
    ("salesOrders.csv", ["salesorders"],
     _order_map("CustomerId", "customerId", with_type=True)),
    ("salesOrderLines.csv", ["salesorderlines"],
     _order_line_map("salesOrderId")),
    ("salesShipments.csv", ["salesshipments"],
     _shipment_map("CustomerId", "customerId")),
    ("salesShipmentLines.csv", ["salesshipmentlines"],
     _shipment_line_map("salesShipmentId", "salesOrderId",
                        "salesOrderLineId")),
]

EXPECTED_TOTAL = 30938


def convert(value, kind):
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if kind == "num":
        num = float(text)
        return int(num) if num == int(num) else num
    if kind == "int":
        return int(float(text))
    if kind == "bool":
        return text.upper() in ("YES", "TRUE", "1", "Y")
    if kind == "date":
        if "T" in text:
            return text
        if len(text) == 10:
            return text + "T00:00:00Z"
        return text.replace(" ", "T") + "Z"
    return text


def row_to_record(row, mapping):
    record = {}
    for header, (attr, kind) in mapping.items():
        raw = row.get(header)
        if kind == "coord":
            if raw and str(raw).strip():
                record[attr] = str(raw).strip()
                parts = str(raw).split(",")
                if len(parts) == 2:
                    try:
                        record["latitude"] = parts[0].strip()
                        record["longitude"] = parts[1].strip()
                    except ValueError:
                        pass
            continue
        value = convert(raw, "str" if kind == "coord_str" else kind)
        if value is not None:
            record[attr] = value
    return record


class Client:
    """Thread-local keep-alive HTTP client with Basic auth."""

    def __init__(self, base_url, user, password):
        parsed = urlparse(base_url)
        self.host, self.port = parsed.hostname, parsed.port or 80
        self.prefix = parsed.path.rstrip("/")
        self.auth = "Basic " + base64.b64encode(
            f"{user}:{password}".encode()).decode()
        self._local = threading.local()

    def _conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = http.client.HTTPConnection(self.host, self.port,
                                              timeout=60)
            self._local.conn = conn
        return conn

    def request(self, method, path, body=None):
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": self.auth}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        for attempt in (1, 2):
            try:
                conn = self._conn()
                conn.request(method, self.prefix + path, payload, headers)
                resp = conn.getresponse()
                data = resp.read().decode("utf-8", "replace")
                return resp.status, data
            except (http.client.HTTPException, OSError) as exc:
                self._local.conn = None
                if attempt == 2:
                    return 0, f"connection error: {exc}"


def extract_list(body_text):
    try:
        data = json.loads(body_text)
    except ValueError:
        return None
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "records", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
    return None


def count_records(body_text):
    """Count records in a GET list response (list or wrapped dict)."""
    records = extract_list(body_text)
    if records is not None:
        return len(records)
    try:
        data = json.loads(body_text)
    except ValueError:
        return None
    if isinstance(data, dict):
        for key in ("count", "total", "totalCount"):
            if isinstance(data.get(key), int):
                return data[key]
    return None


_PAGE_PARAM = {"name": None, "discovered": False}


def verify_count(client, path):
    """Count all records via GET paging (server caps limit at 100).

    Discovers the paging parameter (offset/skip/page/start) once by
    checking whether page 2 starts with a different uid.
    Returns (count, sample_record) or (None, sample) if paging unknown.
    """
    _, body = client.request("GET", f"/{path}?limit=100")
    page = extract_list(body)
    if page is None:
        return None, None
    sample = page[0] if page else None
    if len(page) < 100:
        return len(page), sample
    first_uid = page[0].get("uid")
    if not _PAGE_PARAM["discovered"]:
        for name, value in (("offset", 100), ("skip", 100),
                            ("page", 2), ("start", 100),
                            ("pageNumber", 2), ("pageIndex", 1),
                            ("from", 100), ("Offset", 100)):
            _, body2 = client.request(
                "GET", f"/{path}?limit=100&{name}={value}")
            page2 = extract_list(body2)
            if page2 and page2[0].get("uid") != first_uid:
                _PAGE_PARAM["name"] = name
                print(f"paging param discovered: {name}", flush=True)
                break
        _PAGE_PARAM["discovered"] = True
    name = _PAGE_PARAM["name"]
    if name is None:
        return None, sample
    total = len(page)
    step = 1
    while True:
        if name == "page":
            value = step + 1
        elif name == "pageIndex":
            value = step
        elif name == "pageNumber":
            value = step + 1
        else:
            value = step * 100
        _, body_n = client.request(
            "GET", f"/{path}?limit=100&{name}={value}")
        page_n = extract_list(body_n)
        if not page_n:
            break
        total += len(page_n)
        if len(page_n) < 100:
            break
        step += 1
        if step > 200:  # safety: 20k pages never expected here
            break
    return total, sample


def discover_path(client, candidates):
    for cand in candidates:
        code, _ = client.request("GET", f"/{cand}?limit=1")
        if code == 200:
            return cand
    return None


def load_object(client, path, records, batch_mode, workers):
    """POST all records; return (created, failures list)."""
    failures = []
    created = 0
    if batch_mode:
        chunk = 200
        for i in range(0, len(records), chunk):
            part = records[i:i + chunk]
            code, body = client.request("POST", f"/{path}", part)
            if 200 <= code < 300:
                created += len(part)
            else:
                # Fall back to per-record for this chunk to isolate errors.
                sub_created, sub_fail = load_object(
                    client, path, part, False, workers)
                created += sub_created
                failures.extend(sub_fail)
        return created, failures

    def post_one(record):
        code, body = client.request("POST", f"/{path}", record)
        return record.get("uid"), code, body

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for uid, code, body in pool.map(post_one, records):
            if 200 <= code < 300:
                created += 1
            else:
                failures.append({"uid": uid, "status": code,
                                 "response": body[:300]})
    return created, failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", default="dataset")
    parser.add_argument(
        "--base-url",
        default="http://localhost:52773/api/SC/scdata/v1")
    parser.add_argument("--user", default="SuperUser")
    parser.add_argument("--password", default="SYS")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--report", default="load-report.json")
    args = parser.parse_args(argv)

    client = Client(args.base_url, args.user, args.password)
    code, body = client.request("GET", "/backend-version")
    print(f"backend-version -> {code} {body[:80]}", flush=True)
    if code != 200:
        print("FATAL: Data API not reachable/auth failed", flush=True)
        return 1

    dataset_dir = Path(args.dataset_dir)
    report = {"objects": [], "batch_mode": None}
    batch_mode = None  # decided on first object with >=2 records
    total_expected = total_created = 0
    started = time.time()

    for filename, candidates, mapping in OBJECTS:
        csv_path = dataset_dir / filename
        with open(csv_path, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        records = [row_to_record(r, mapping) for r in rows]
        path = discover_path(client, candidates)
        entry = {"file": filename, "path": path,
                 "expected": len(records)}
        if path is None:
            entry.update(created=0, failures=[{
                "uid": None, "status": 404,
                "response": f"no candidate path answered 200: {candidates}"}])
            report["objects"].append(entry)
            total_expected += len(records)
            print(f"{filename}: PATH NOT FOUND {candidates}", flush=True)
            continue

        if batch_mode is None and len(records) >= 2:
            probe, rest = records[:2], records[2:]
            code, body = client.request("POST", f"/{path}", probe)
            print(f"batch probe POST /{path} [2 records] -> {code} "
                  f"{body[:200]}", flush=True)
            if 200 <= code < 300:
                # Verify both landed before trusting batch mode.
                _, list_body = client.request("GET", f"/{path}?limit=100")
                n = count_records(list_body)
                batch_mode = bool(n is not None and n >= 2)
                created_probe = 2 if batch_mode else 0
                if not batch_mode:
                    # Array accepted but records missing: reload all singly.
                    rest = records
                    created_probe = 0
            else:
                batch_mode = False
                rest = records
                created_probe = 0
            report["batch_mode"] = batch_mode
            print(f"batch_mode={batch_mode}", flush=True)
            created, failures = load_object(
                client, path, rest, batch_mode, args.workers)
            created += created_probe
        else:
            created, failures = load_object(
                client, path, records, bool(batch_mode), args.workers)

        # Verify count via GET paging (server caps limit at 100).
        get_count, sample = verify_count(client, path)
        if sample is not None:
            print(f"  sample: {json.dumps(sample)[:300]}", flush=True)
        entry.update(created=created, failed=len(failures),
                     get_count=get_count,
                     failures=failures[:20],
                     failure_sample_total=len(failures))
        report["objects"].append(entry)
        total_expected += len(records)
        total_created += created
        print(f"{filename} -> /{path}: expected={len(records)} "
              f"created={created} failed={len(failures)} "
              f"get_count={get_count} "
              f"({time.time() - started:.0f}s elapsed)", flush=True)
        for fail in failures[:3]:
            print(f"  FAIL uid={fail['uid']} status={fail['status']} "
                  f"{fail['response'][:200]}", flush=True)

    report["total_expected"] = total_expected
    report["total_created"] = total_created
    report["expected_total_reference"] = EXPECTED_TOTAL
    report["elapsed_seconds"] = round(time.time() - started, 1)
    Path(args.report).write_text(json.dumps(report, indent=2),
                                 encoding="utf-8")
    # get_count is None for >100-record objects when the API exposes no
    # paging parameter; crunchco/verify_counts.py (SQL) proves those.
    ok = (total_created == total_expected
          and all(o.get("get_count") in (None, o["expected"])
                  for o in report["objects"]))
    print(f"TOTAL created={total_created}/{total_expected} "
          f"batch_mode={report['batch_mode']} "
          f"elapsed={report['elapsed_seconds']}s "
          f"{'ALL OK' if ok else 'MISMATCH/FAILURES PRESENT'}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
