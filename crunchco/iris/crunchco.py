"""CrunchCo Supply Chain Tools — core logic (Tasks 1, 2 & 3).

Pure-stdlib Python so the same functions can run as IRIS Embedded Python
behind a thin %CSP.REST dispatch class, and standalone for local testing.

Task 2 (FEFO): lots sorted by nearest ExpirationDate first, expiry-risk
buckets, and a FEFO pick/allocation plan that never allocates expired lots
unless explicitly allowed.
Task 1 (supplier on-time KPI): per-supplier delivered shipments compared
against RequestedDeliveryDate (and CommittedDeliveryDate), with late-day
statistics and currently in-transit shipments flagged at risk by ETA.
Task 3 (warehouse humidity alerts): humidity readings per warehouse
location (the contest dataset has no humidity column, so readings come
from a weather feed -- Open-Meteo by warehouse coordinates, see
tools/fetch_humidity.py -- or warehouse sensors) evaluated against
warning/critical thresholds and emitted as issue-management records,
annotated with the inventory at risk at that location (FEFO tie-in).

Data input: normalized payload JSON produced by tools/load_dataset.py
(records with CSV headers preserved, dates ISO-8601 UTC). When running on a
live SCO instance, the same record shapes come from the SCO Data API.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_AS_OF = "2026-12-11T00:00:00Z"  # dataset snapshot date


def parse_dt(value):
    """Parse ISO-8601 (Z or offset) or 'YYYY-MM-DD[ HH:MM:SS]' -> aware dt."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if "T" not in text:
        text = text.replace(" ", "T")
        if len(text) == 10:
            text += "T00:00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_records(data_dir, name):
    path = Path(data_dir) / f"{name}.json"
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["records"]


# ---------------------------------------------------------------------------
# Task 2 — FEFO
# ---------------------------------------------------------------------------

def fefo_lots(inventory, products=None, as_of=DEFAULT_AS_OF,
              within_days=None, product_id=None, location_id=None,
              include_expired=True, include_empty=False, limit=None):
    """Return inventory lots in FEFO order (nearest expiry first).

    Each lot is annotated with days_to_expiry (relative to as_of, floor of
    whole days; negative = already expired), expired flag, risk bucket
    (expired / <=30d / <=90d / <=180d / >180d) and product name if known.
    Lots without an ExpirationDate sort last and get bucket 'unknown'.
    """
    as_of_dt = parse_dt(as_of)
    names = {p.get("ID"): p.get("Name") for p in (products or [])}
    lots = []
    for rec in inventory:
        qty = _num(rec.get("Quantity"))
        if not include_empty and qty <= 0:
            continue
        if product_id and rec.get("ProductId") != product_id:
            continue
        if location_id and rec.get("LocationId") != location_id:
            continue
        exp = parse_dt(rec.get("ExpirationDate"))
        if exp is None:
            days, bucket, expired = None, "unknown", False
        else:
            delta_seconds = (exp - as_of_dt).total_seconds()
            days = int(delta_seconds // 86400)
            expired = exp < as_of_dt
            if expired:
                bucket = "expired"
            elif days <= 30:
                bucket = "0-30d"
            elif days <= 90:
                bucket = "31-90d"
            elif days <= 180:
                bucket = "91-180d"
            else:
                bucket = ">180d"
        if expired and not include_expired:
            continue
        if within_days is not None and (days is None or days > within_days):
            continue
        lots.append({
            "lot_id": rec.get("uid") or rec.get("id"),
            "product_id": rec.get("ProductId"),
            "product_name": names.get(rec.get("ProductId")),
            "location_id": rec.get("LocationId"),
            "quantity": qty,
            "uom": rec.get("UoM"),
            "expiration_date": rec.get("ExpirationDate"),
            "days_to_expiry": days,
            "expired": expired,
            "risk_bucket": bucket,
        })
    lots.sort(key=lambda l: (l["expiration_date"] is None,
                             l["expiration_date"] or "",
                             l["lot_id"] or ""))
    if limit is not None:
        lots = lots[: int(limit)]
    return lots


def fefo_summary(inventory, as_of=DEFAULT_AS_OF):
    """Expiry-risk summary over all non-empty lots (dashboard headline)."""
    lots = fefo_lots(inventory, as_of=as_of)
    buckets = {}
    for lot in lots:
        b = buckets.setdefault(lot["risk_bucket"],
                               {"lots": 0, "quantity": 0.0})
        b["lots"] += 1
        b["quantity"] += lot["quantity"]
    total_qty = sum(l["quantity"] for l in lots)
    at_risk_qty = sum(l["quantity"] for l in lots
                      if l["risk_bucket"] in ("expired", "0-30d"))
    return {
        "as_of": as_of,
        "total_lots": len(lots),
        "total_quantity": total_qty,
        "buckets": buckets,
        "expired_lots": buckets.get("expired", {}).get("lots", 0),
        "expiring_30d_lots": buckets.get("0-30d", {}).get("lots", 0),
        "quantity_at_risk_30d": at_risk_qty,
        "pct_quantity_at_risk_30d": (round(100.0 * at_risk_qty / total_qty, 2)
                                     if total_qty else 0.0),
        "nearest_expiry": lots[0]["expiration_date"] if lots else None,
    }


def fefo_pick(inventory, product_id, quantity, as_of=DEFAULT_AS_OF,
              location_id=None, allow_expired=False):
    """FEFO allocation plan: take from nearest-expiry lots first.

    Expired lots are skipped unless allow_expired. Returns the picks plus
    fulfilled/shortfall so a caller can see partial fulfilment explicitly.
    """
    wanted = _num(quantity)
    if wanted <= 0:
        raise ValueError("quantity must be > 0")
    lots = fefo_lots(inventory, as_of=as_of, product_id=product_id,
                     location_id=location_id,
                     include_expired=allow_expired)
    picks, remaining = [], wanted
    for lot in lots:
        if remaining <= 0:
            break
        take = min(lot["quantity"], remaining)
        if take <= 0:
            continue
        picks.append({
            "lot_id": lot["lot_id"],
            "expiration_date": lot["expiration_date"],
            "days_to_expiry": lot["days_to_expiry"],
            "expired": lot["expired"],
            "quantity_taken": take,
            "quantity_remaining_in_lot": lot["quantity"] - take,
        })
        remaining -= take
    return {
        "product_id": product_id,
        "requested": wanted,
        "allocated": wanted - remaining,
        "shortfall": remaining,
        "fully_fulfilled": remaining == 0,
        "picks": picks,
    }


# ---------------------------------------------------------------------------
# Task 1 — supplier on-time KPI
# ---------------------------------------------------------------------------

def supplier_kpi(shipments, suppliers=None, as_of=DEFAULT_AS_OF):
    """On-time delivery KPI per supplier from supply shipments.

    Delivered: DeliveryDate <= RequestedDeliveryDate counts on-time
    (committed-date rate reported alongside). In transit (no DeliveryDate):
    at risk when ETA > RequestedDeliveryDate. Sorted worst on-time first,
    which is the order Sam needs on Monday morning.
    """
    names = {s.get("ID"): s.get("Name") for s in (suppliers or [])}
    by_supplier = {}
    for rec in shipments:
        sup = rec.get("SupplierId")
        row = by_supplier.setdefault(sup, {
            "supplier_id": sup,
            "supplier_name": names.get(sup),
            "delivered": 0, "on_time": 0, "late": 0,
            "on_time_vs_committed": 0,
            "_late_days": [],
            "in_transit": 0, "in_transit_at_risk": 0,
        })
        req = parse_dt(rec.get("RequestedDeliveryDate"))
        committed = parse_dt(rec.get("CommittedDeliveryDate"))
        delivered = parse_dt(rec.get("DeliveryDate"))
        if delivered is not None:
            row["delivered"] += 1
            if req is not None and delivered <= req:
                row["on_time"] += 1
            elif req is not None:
                row["late"] += 1
                row["_late_days"].append(
                    (delivered - req).total_seconds() / 86400.0)
            if committed is not None and delivered <= committed:
                row["on_time_vs_committed"] += 1
        else:
            row["in_transit"] += 1
            eta = parse_dt(rec.get("ETA"))
            if eta is not None and req is not None and eta > req:
                row["in_transit_at_risk"] += 1
    result = []
    for row in by_supplier.values():
        late_days = row.pop("_late_days")
        d = row["delivered"]
        row["on_time_pct"] = round(100.0 * row["on_time"] / d, 1) if d else None
        row["on_time_vs_committed_pct"] = (
            round(100.0 * row["on_time_vs_committed"] / d, 1) if d else None)
        row["avg_late_days"] = (round(sum(late_days) / len(late_days), 2)
                                if late_days else None)
        row["max_late_days"] = round(max(late_days), 2) if late_days else None
        result.append(row)
    result.sort(key=lambda r: (r["on_time_pct"] is None,
                               r["on_time_pct"] or 0.0,
                               r["supplier_id"] or ""))
    return {"as_of": as_of, "suppliers": result}


# ---------------------------------------------------------------------------
# Task 3 — warehouse humidity alerts -> issue management
# ---------------------------------------------------------------------------

HUMIDITY_WARN_PCT = 65.0      # sustained RH above this risks mould/caking
HUMIDITY_CRITICAL_PCT = 75.0  # immediate dehumidification / inspection

_HUMIDITY_ACTIONS = {
    "warning": ("Check dehumidifiers and door seals; inspect hygroscopic "
                "stock (flour, sugar, mixes) within 24h."),
    "critical": ("Start dehumidification now; quarantine and inspect "
                 "moisture-sensitive lots before picking; escalate to "
                 "warehouse lead."),
}


def humidity_alerts(readings, locations=None, inventory=None,
                    as_of=DEFAULT_AS_OF,
                    warn_pct=HUMIDITY_WARN_PCT,
                    critical_pct=HUMIDITY_CRITICAL_PCT):
    """Evaluate humidity readings and emit issue-management alerts.

    readings: [{location_id, humidity_pct, temperature_c?, observed_at,
    source?}]. One open issue per location per UTC day: repeat readings
    update the same issue (peak humidity wins, severity escalates),
    which is how an issue tracker should behave instead of spamming a
    new ticket per sensor tick. Locations at/below warn_pct produce no
    issue and are listed under locations_ok.

    Each alert carries the inventory exposed at that location (lots,
    quantity, and the FEFO <=30d expiry-risk quantity) so Sam sees what
    stock the humidity threatens, not just a weather number.
    """
    if warn_pct >= critical_pct:
        raise ValueError("warn_pct must be < critical_pct")
    names = {l.get("ID"): l.get("Name") for l in (locations or [])}
    issues = {}
    checked = {}
    for rec in readings:
        loc = rec.get("location_id")
        humidity = _num(rec.get("humidity_pct"), default=None)
        if loc is None or humidity is None:
            continue
        observed = parse_dt(rec.get("observed_at")) or parse_dt(as_of)
        checked[loc] = max(checked.get(loc, 0.0), humidity)
        if humidity <= warn_pct:
            continue
        severity = "critical" if humidity >= critical_pct else "warning"
        day = observed.strftime("%Y-%m-%d")
        issue_id = f"HUM-{loc}-{day}"
        issue = issues.get(issue_id)
        if issue is None:
            issue = {
                "issue_id": issue_id,
                "type": "warehouse_humidity",
                "status": "open",
                "severity": severity,
                "location_id": loc,
                "location_name": names.get(loc),
                "humidity_pct": humidity,
                "peak_humidity_pct": humidity,
                "threshold_pct": (critical_pct if severity == "critical"
                                  else warn_pct),
                "temperature_c": rec.get("temperature_c"),
                "first_observed_at": observed.strftime(
                    "%Y-%m-%dT%H:%M:%SZ"),
                "last_observed_at": observed.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "reading_count": 0,
                "source": rec.get("source"),
            }
            issues[issue_id] = issue
        issue["reading_count"] += 1
        issue["last_observed_at"] = max(
            issue["last_observed_at"],
            observed.strftime("%Y-%m-%dT%H:%M:%SZ"))
        if humidity > issue["peak_humidity_pct"]:
            issue["peak_humidity_pct"] = humidity
            issue["humidity_pct"] = humidity
            issue["temperature_c"] = rec.get("temperature_c")
        if severity == "critical":
            issue["severity"] = "critical"
            issue["threshold_pct"] = critical_pct

    alerts = []
    for issue in issues.values():
        loc = issue["location_id"]
        lots = fefo_lots(inventory or [], as_of=as_of, location_id=loc)
        issue["affected_inventory"] = {
            "lots": len(lots),
            "quantity": sum(l["quantity"] for l in lots),
            "quantity_expiring_30d": sum(
                l["quantity"] for l in lots
                if l["risk_bucket"] in ("expired", "0-30d")),
        }
        issue["summary"] = (
            f"Humidity {issue['peak_humidity_pct']:.0f}% at "
            f"{issue['location_name'] or loc} exceeds "
            f"{issue['severity']} threshold "
            f"{issue['threshold_pct']:.0f}% RH")
        issue["recommended_action"] = _HUMIDITY_ACTIONS[issue["severity"]]
        alerts.append(issue)
    alerts.sort(key=lambda a: (a["severity"] != "critical",
                               -a["peak_humidity_pct"],
                               a["location_id"]))
    alerted = {a["location_id"] for a in alerts}
    return {
        "as_of": as_of,
        "thresholds": {"warn_pct": warn_pct, "critical_pct": critical_pct},
        "locations_checked": sorted(checked),
        "locations_ok": sorted(l for l in checked if l not in alerted),
        "open_issues": len(alerts),
        "alerts": alerts,
    }
