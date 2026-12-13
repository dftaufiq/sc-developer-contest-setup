"""IRIS Embedded Python adapter for CrunchCo Supply Chain Tools.

Runs inside InterSystems IRIS (namespace SC) behind CrunchCo.REST
(%CSP.REST). Reads the loaded SCO dataset from SC_Data.* tables via
iris.sql, maps rows to the record shapes crunchco.py expects, and
returns JSON strings. The business logic itself lives in crunchco.py
and is shared verbatim with the standalone API.
"""

import json
import traceback
from datetime import datetime, timezone

import crunchco


def _iso(value):
    """Normalize IRIS timestamp values (datetime or str) to ISO-8601 Z."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = str(value).strip().replace(" ", "T")
    if text.endswith("+00:00"):
        text = text[:-6] + "Z"
    return text


def _rows(sql):
    import iris
    return [tuple(row) for row in iris.sql.exec(sql)]


def _inventory():
    records = []
    for uid, product_id, location_id, qty, uom, exp in _rows(
            "SELECT uid, productId, siteLocationId, quantity, "
            "quantityUom, expirationDate FROM SC_Data.ProductInventory"):
        records.append({
            "uid": uid, "ProductId": product_id, "LocationId": location_id,
            "Quantity": qty, "UoM": uom, "ExpirationDate": _iso(exp)})
    return records


def _named(table):
    return [{"ID": uid, "Name": name}
            for uid, name in _rows(f"SELECT uid, name FROM SC_Data.{table}")]


def _shipments():
    records = []
    for sup, req, committed, delivered, eta in _rows(
            "SELECT supplierId, requestedTimeOfArrival, "
            "committedTimeOfArrival, deliveredDateTime, "
            "estimatedTimeOfArrival FROM SC_Data.SupplyShipment"):
        records.append({
            "SupplierId": sup,
            "RequestedDeliveryDate": _iso(req),
            "CommittedDeliveryDate": _iso(committed),
            "DeliveryDate": _iso(delivered),
            "ETA": _iso(eta)})
    return records


def _wrap(fn):
    try:
        return json.dumps(fn())
    except Exception:
        return json.dumps({"error": traceback.format_exc(limit=3)})


def health_json():
    return _wrap(lambda: {
        "status": "ok", "service": "crunchco-supply-chain",
        "runtime": "IRIS Embedded Python + %CSP.REST",
        "inventory_lots": len(_inventory())})


def fefo_summary_json():
    return _wrap(lambda: crunchco.fefo_summary(_inventory()))


def fefo_lots_json(within_days=30, limit=8):
    def build():
        lots = crunchco.fefo_lots(
            _inventory(), products=_named("Product"),
            within_days=int(within_days), limit=int(limit))
        return {"as_of": crunchco.DEFAULT_AS_OF,
                "count": len(lots), "lots": lots}
    return _wrap(build)


def supplier_kpi_json():
    return _wrap(lambda: crunchco.supplier_kpi(
        _shipments(), suppliers=_named("Supplier")))


def humidity_alerts_json(rh=None, location_id="LOC-WARE-001"):
    """Humidity alerts from a live reading.

    The contest dataset has no humidity column; readings come from a
    weather feed / sensors. Pass ?rh=<percent> to evaluate a reading
    now; without one, report thresholds and checked locations only.
    """
    def build():
        locations = [{"ID": uid, "Name": name, "Type": typ}
                     for uid, name, typ in _rows(
                         "SELECT uid, name, type FROM SC_Data.Location")]
        if rh is None or rh == "":
            return {
                "as_of": crunchco.DEFAULT_AS_OF,
                "thresholds": {"warn_pct": crunchco.HUMIDITY_WARN_PCT,
                               "critical_pct": crunchco.HUMIDITY_CRITICAL_PCT},
                "locations_checked": [location_id],
                "locations_ok": [location_id],
                "open_issues": 0, "alerts": [],
                "note": "No live reading supplied; pass ?rh=<percent> or "
                        "run the weather-feed fetch."}
        readings = [{"location_id": location_id,
                     "humidity_pct": float(rh),
                     "observed_at": crunchco.DEFAULT_AS_OF}]
        return crunchco.humidity_alerts(
            readings, locations=locations, inventory=_inventory())
    return _wrap(build)
