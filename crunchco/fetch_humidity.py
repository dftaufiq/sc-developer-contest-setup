"""Fetch current warehouse humidity from Open-Meteo (free, no API key).

The contest dataset has no humidity column, so Task 3 readings come from
a weather feed keyed by warehouse coordinates (locations.csv). Writes
crunchco/humidity_readings.json in the same {"records": [...]} shape as
the dataset payloads, consumed by crunchco.humidity_alerts / the
/crunchco/humidity/alerts route. In production the same record shape would
come from warehouse RH sensors.

Usage: python3 crunchco/fetch_humidity.py [--out-dir crunchco]
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

OPEN_METEO = ("https://api.open-meteo.com/v1/forecast"
              "?latitude={lat}&longitude={lng}"
              "&current=relative_humidity_2m,temperature_2m")


def fetch_reading(location):
    url = OPEN_METEO.format(lat=location["latitude"],
                            lng=location["longitude"])
    req = urllib.request.Request(url, headers={"User-Agent": "crunchco/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    current = data["current"]
    observed = current["time"]  # ISO local-to-UTC (timezone=GMT default)
    if len(observed) == 16:
        observed += ":00Z"
    return {
        "location_id": location["ID"],
        "humidity_pct": current["relative_humidity_2m"],
        "temperature_c": current["temperature_2m"],
        "observed_at": observed,
        "source": "open-meteo",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    script_dir = Path(__file__).resolve().parent
    parser.add_argument("--out-dir", default=str(script_dir / "out"))
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)
    locations = json.loads(
        (out_dir / "locations.json").read_text(encoding="utf-8"))["records"]
    warehouses = [l for l in locations
                  if l.get("Type") == "Warehouse"
                  and l.get("latitude") is not None]
    readings = [fetch_reading(w) for w in warehouses]
    payload = {"source": "open-meteo", "records": readings}
    (out_dir / "humidity_readings.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8")
    for r in readings:
        print(f"{r['location_id']}: {r['humidity_pct']}% RH, "
              f"{r['temperature_c']}C at {r['observed_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
