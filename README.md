# CrunchCo Supply Chain Tools

**TL;DR** — A Monday-morning control screen for Sam, warehouse manager at
CrunchCo Distribution, built on InterSystems Supply Chain Orchestrator
(SCO) Community Edition for the *Holiday Rush Supply Chain* contest. One
command installs everything — SCO, the full 30,938-row contest dataset,
and the app — and Sam opens **http://localhost:52773/crunchco/** to see,
on one screen: which suppliers deliver late (worst: **59.6% on-time**),
how much stock is about to expire (**63.46%** of units expire within
30 days), which lots to pick first (FEFO), and whether warehouse humidity
needs an issue raised. All four contest tasks are answered by
**Embedded Python** logic behind a thin `%CSP.REST` dispatch, reading the
live SCO data model (`SC_Data.*`) in namespace `SC`.

![CrunchCo dashboard](crunchco/dashboard-screenshot.png)

*Dashboard rendered from the real contest dataset (snapshot 11 Dec 2026).
The same HTML file is served by IRIS at `/crunchco/`; every number on it
comes from the JSON endpoints below, verified against the live instance.*

## The four contest tasks

### 1. Supplier Performance KPI — who delivers late, and how often
`GET /crunchco/kpi/suppliers` computes, per supplier, delivered supply
shipments vs. their requested delivery date: on-time %, late count,
average/max late days, and in-transit shipments already at risk by ETA.
On the contest data Sam's first phone call is obvious:
**SUP-0005 Prairie Crunch Snacks — 59.6% on-time**, then SUP-0002 at
63.7%; the best supplier (SUP-0006) runs at 97.4%. The dashboard shows
all six suppliers with on-time bars so the ranking is visible at a glance.

### 2. Next-Expiring Lot API — FEFO picking
- `GET /crunchco/fefo/summary` — expiry-risk buckets. Headline finding:
  **63.46% of stocked quantity expires within 30 days**; 8 lots
  (5,091 units) are already expired and 64 lots (72,833 units) expire
  within 30 days.
- `GET /crunchco/fefo/lots?within_days=30&limit=8` — in-stock lots
  nearest expiry first, so the warehouse packs oldest good stock first.
  The core logic also implements a FEFO pick/allocation plan that never
  allocates expired lots unless explicitly allowed (unit-tested).

### 3. Humidity Alerts — hear about damp air before the cookies go stale
The contest dataset has no humidity column, so readings come from a
weather feed: `crunchco/fetch_humidity.py` pulls current relative
humidity from Open-Meteo (free, no key) at the warehouse coordinates in
`locations.csv` — in production the same record shape would come from
warehouse RH sensors. `GET /crunchco/humidity/alerts` evaluates readings
against warning (>65% RH) and critical (≥75% RH) thresholds and emits
issue-management records: one open issue per location per day, severity
escalation with peak humidity, a recommended action, and the inventory
at risk at that location (lots and quantity expiring ≤30 days — the FEFO
tie-in). Try it without waiting for bad weather:
`GET /crunchco/humidity/alerts?rh=82` returns a critical issue for
LOC-WARE-001 with its affected inventory from live SQL. Writing such an
issue into SCO issue management is proven: `POST /api/SC/scdata/v1/issues`
with `issueCategory=warehouse_humidity`, `triggerType=externalEvent`
returns **201** (see `crunchco/probe_issue.py`).

### 4. Warehouse Dashboard — Sam's one screen
`GET /crunchco/` serves a single-file dashboard (no external
dependencies): four KPI cards (expiry risk %, expired lots, worst
supplier on-time %, open humidity issues), FEFO risk buckets, a
"pick these first" table of the 8 nearest-expiring lots, the supplier
KPI table, and the humidity panel. It consumes exactly the JSON
endpoints above — what Sam sees is what the API returns.

## Install (one command)

Requirements: Docker with Compose v2, Python 3 (standard library only),
curl, git.

```bash
git clone https://github.com/dftaufiq/sc-developer-contest-setup.git
cd sc-developer-contest-setup
./crunchco/install.sh
# then open http://localhost:52773/crunchco/
```

`install.sh` does the whole job from a clean clone, with no extra
repositories to fetch:

1. Starts SCO Community Edition
   (`supplychainorchestrator-community:2026.1-1.7.3`) + IRIS Web Gateway
   from the root `docker-compose.yml` (adapted from the official
   [sco-community-setup-example](https://github.com/intersystems-community/sco-community-setup-example), MIT).
2. Waits for the SCO portal, then clears the `ChangePassword` flag the
   CE image ships on SuperUser — without this fix, Data API Basic auth
   (`SuperUser:SYS`) is rejected with 401.
3. Loads all 17 contest CSVs (**30,938 rows**) through the SCO Data API
   (`crunchco/load_dataset_api.py`, ~2 minutes) and verifies every
   table's row count against SQL `COUNT(*)` (`crunchco/verify_counts.py`).
4. Installs the Embedded Python modules and the `CrunchCo.REST`
   dispatch, creates the `/crunchco` web application, and probes every
   endpoint over HTTP before declaring success.

Login for the SCO portal: `SuperUser` / `SYS`, namespace `SC`.
Stop everything with `docker compose down`.

Prefer the organizers' original dev setup (SCO + SCO Workbench)?
`./setup.sh` still works, and `./crunchco/setup-crunchco.sh` layers the
dataset load + wiring on top of it. Both paths end at the same dashboard.

### IPM package
`module.xml` packages the app for InterSystems Package Manager. Into a
running SCO/IRIS instance (namespace `SC`):

```bash
zpm "load /path/to/sc-developer-contest-setup"
```

This is intended to install `CrunchCo.REST`, copy the Embedded Python
modules and dashboard into the IRIS python directory, and create the
`/crunchco` web application. Honest status: against the SCO Community
Edition image, `zpm load` currently fails inside IPM's own module import
(ERROR #5770, reproduced in CI — see `.github/workflows/packaging.yml`),
so the Docker one-command install above is the proven path today and
the IPM bonus is not claimed yet. (Dataset loading remains the Data API
step in `install.sh`, because the contest CSVs belong in SCO's own data
model.)

## Architecture

```
Browser ──► Web Gateway :52773 ──► /crunchco  (%CSP.REST, CrunchCo.REST)
                                      │  thin ObjectScript shell
                                      ▼
                              Embedded Python
                              crunchco_iris.py  (adapter: iris.sql reads)
                              crunchco.py       (all business logic)
                                      │
                                      ▼
                              SC_Data.* tables (namespace SC)
                              loaded via SCO Data API from dataset/*.csv
```

- **`crunchco/iris/crunchco.py`** — pure-stdlib Python: FEFO lots/summary/
  pick, supplier on-time KPI, humidity alert rules. The identical file
  runs standalone for unit tests (15/15 passing, including checks
  against the real dataset) and inside IRIS as Embedded Python.
- **`crunchco/iris/crunchco_iris.py`** — adapter mapping `SC_Data.*`
  rows to the record shapes the logic expects.
- **`crunchco/iris/CrunchCo/REST.cls`** — `%CSP.REST` dispatch; each
  route delegates to a `[Language = python]` method.
- **`crunchco/dashboard.html`** — the one-screen dashboard.
- **`crunchco/load_dataset_api.py` / `verify_counts.py`** — dataset
  load + two-way count verification (Data API paging and SQL).
- **`crunchco/fetch_humidity.py`** — Open-Meteo humidity feed.
- **`crunchco/probe_issue.py`** — proves humidity issues can be written
  to SCO issue management (POST 201).

### What we learned building this (honest notes)
- The SCO Bulk Upload endpoint's item schema is not documented in the
  instance (no OpenAPI spec; ~50 payload variants all returned
  `400 "Upload type not supported"`), so the dataset is loaded per-record
  through the Data API instead — batch/array POST is not supported
  either. 30,938 records load in ~112 s with 16 workers.
- Several numeric-looking fields are typed as strings in SCO
  (`latitude`/`longitude`, line numbers); numeric values are rejected.
- Foreign keys are enforced only for some objects (Supplier/Customer/
  InventoryThreshold fail without their Location), so load order is
  master-data-first.
- The CE image ships SuperUser with `ChangePassword=1`, which silently
  breaks Data API Basic auth until cleared inside the container — the
  install script handles it.

### Limitations
- Humidity alerting is evaluated on demand from the weather feed; there
  is no background scheduler raising issues automatically yet (the
  issue-write path itself is proven, see Task 3).
- The dashboard is read-only: Sam sees decisions, but confirming a pick
  or calling a supplier happens outside the app.
- Analytics Cube / DeepSee artifacts are not used; KPIs are computed in
  Embedded Python over `SC_Data.*` so every number is unit-testable and
  identical in and out of IRIS.

## Technology Bonus Table

| Bonus | Points | Evidence |
|---|---|---|
| Embedded Python | 3 | All business logic in `crunchco/iris/crunchco.py`, executed inside IRIS via `[Language = python]` methods in `crunchco/iris/CrunchCo/REST.cls`; live `/crunchco/fefo/summary` returns 63.46% expiry risk from `SC_Data.*` |
| Docker Container Usage | 2 | Root `docker-compose.yml` (SCO CE + Web Gateway) + `./crunchco/install.sh` one-command launch; clean-checkout install proven in GitHub Actions (`.github/workflows/packaging.yml`) |
| Find a Bug in Supply Chain Orchestrator | 3 | Two reproducible Data API bugs reported: [latitude/longitude and lineNumber are string-typed, numeric JSON rejected with 400 #9406](https://github.com/intersystems-community/sco-bug-reports/issues/81) and [foreign-key enforcement is inconsistent, 500 #5829 vs dangling references accepted](https://github.com/intersystems-community/sco-bug-reports/issues/82) |
| Video | 3 | [Demo video on YouTube](https://www.youtube.com/watch?v=vAa0ddCMvQ4) — dashboard walkthrough: supplier KPI, FEFO pick-first lots, humidity alert flow |
| First Article on Developer Community | 2 | [CrunchCo Supply Chain Tools: FEFO, Supplier KPIs and Humidity Alerts on InterSystems Supply Chain Orchestrator](https://community.intersystems.com/post/crunchco-supply-chain-tools-fefo-supplier-kpis-and-humidity-alerts-intersystems-supply-chain) (published, on moderation) |
| Second Article on Developer Community | 1 | [One Python Module, Three Runtimes: Testing Embedded Python Logic Outside IRIS](https://community.intersystems.com/post/one-python-module-three-runtimes-testing-embedded-python-logic-outside-iris) (published 16 Dec 2026) |
| Complete the Survey | 1 | Contest survey submitted via the official Microsoft Forms link on 16 Dec 2026, with the registered Open Exchange email and project link included |
| Online Demo | 2 | [Live demo on InterSystems Developer Cloud](https://crunchco-supply-chain.developer.iris-cloud.app/crunchco/) — public, no login; dashboard, `/crunchco/health`, FEFO summary (63.46% expiry risk) and supplier KPI (59.6% worst on-time) verified live on 19 Dec 2026 |

**Claimed total: 17 points.**

Planned before the deadline, not yet claimed: IPM Package Deployment (2)
— `module.xml` is in the repo, but `zpm load` into the SCO Community
Edition image currently fails inside IPM itself (ERROR #5770 on module
import, reproduced in CI), so we do not claim it until a registry
install is proven.

## Contest context
Built for the InterSystems Programming Contest: Holiday Rush Supply
Chain (Open Exchange contest #50) on the organizers' starter repo and
dataset — see [CONTEST_DESCRIPTION.md](CONTEST_DESCRIPTION.md). Dataset
snapshot: 11 Dec 2026. MIT licensed.
