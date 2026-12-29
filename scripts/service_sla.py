#!/usr/bin/env python3
"""Compute monthly SLA breaches per Global Cache and per Global Broker.

For each service type in SERVICES and each month in the window (the 6 previous full months plus the
current month so far):
  prometheus_breach_hours = count_over_time(METRIC[month]) - sum_over_time(METRIC[month])
  exempted_hours          = sum of exemption_hours of the service's exemptions that START in that month
                            (an exemption with global_service "all" counts for every service of its type)
  sla_breaches            = max(0, prometheus_breach_hours - exempted_hours)

A service type can also have a "disputed" flag (see SERVICES). Its hours are reported as disputed_hours, for
information only: they stay in prometheus_breach_hours and are never subtracted.

Full months are queried at the first second of the next month with a range equal to the month's length.
The current month is queried at "now" with a range from the 1st of the month 00:00 UTC.
Once a full month has been saved, its prometheus_breach_hours (and disputed_hours) are kept even if
Prometheus no longer holds all of its hours; only the exempted hours are updated. Delete the month's file to count it again.
METRIC can change from one month to the next (see SERVICES); months before the first metric are skipped.

Results go to results/<dir>/<YYYY-MM>.json (one file per month), and every run also rebuilds
results/<dir>/sla.json and sla.csv (one row per month and service, for Grafana) and index.json
(every month, for the results page).
Run with --export-only to rebuild those files without querying Prometheus. Months outside the window are
never touched, so closed history stays as it was last computed.

Environment (all optional):
  PROMETHEUS_URL  default https://globalbroker.meteo.fr/prometheus
  SLA_MONTHS      number of full months before the current one, default 6
  DATA_DIR        default data
  RESULTS_DIR     default results
  PROMETHEUS_USERNAME, PROMETHEUS_PASSWORD
                  HTTP basic authentication (the workflow passes the USERNAME and PASSWORD secrets)
  NOW             override "now" (ISO 8601 UTC, e.g. 2026-12-03T20:00:00Z), for tests
Standard library only.
"""
import base64
import csv
import glob
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "https://globalbroker.meteo.fr/prometheus").rstrip("/")
MONTHS = int(os.environ.get("SLA_MONTHS", "6"))
DATA_DIR = os.environ.get("DATA_DIR", "data")
CONFIG_PATH = os.environ.get("CONFIG_PATH", "config/global-services.json")
RESULTS_DIR = os.environ.get("RESULTS_DIR", "results")
ALL = "all"  # global_service value of an exemption covering every service of its type

# type:    service_type in the configuration and the exemptions
# dir:     folder under RESULTS_DIR
# key:     name of the services object in the results files
# column:  name of the service column in sla.json and sla.csv
# label:   Prometheus label holding the service id
# metrics: [(first month, hourly flag: 1 = SLA met, 0 = breach)], oldest first
# disputed: optional hourly flag, 1 = the breach needs a human decision
SERVICES = [
    {
        "type": "Global Cache", "dir": "global-cache", "key": "caches",
        "column": "global_cache", "label": "global_cache",
        "metrics": [("0000-00", "wmo_wis2:scgc_cache_sla_met_combined_broad:1h"),
                    ("2027-01", "wmo_wis2:scgc_sla_met:1h")],  # WIS2 Guide, appendix A.2
    },
    {
        "type": "Global Broker", "dir": "global-broker", "key": "brokers",
        "column": "global_broker", "label": "centre_id",
        "metrics": [("2026-12", "wmo_wis2:scgb_sla_met:1h")],  # WIS2 Guide, appendix A.1
        "disputed": "wmo_wis2:scgb_sla_disputed:1h",
    },
]


def utc(dt_str):
    return datetime.strptime(dt_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def month_start(year, month):
    return datetime(year, month, 1, tzinfo=timezone.utc)


def add_months(dt, n):
    y, m = divmod(dt.year * 12 + (dt.month - 1) + n, 12)
    return month_start(y, m + 1)


def get_now():
    v = os.environ.get("NOW")
    return utc(v) if v else datetime.now(timezone.utc).replace(microsecond=0)


def window_start(now, months=MONTHS):
    """1st of the month, `months` months before the current one (00:00 UTC)."""
    return add_months(month_start(now.year, now.month), -months)


def periods(now, months=MONTHS):
    """[(label, start, end, query_time, complete)] oldest first."""
    out = []
    current = month_start(now.year, now.month)
    for i in range(months, 0, -1):
        s = add_months(current, -i)
        e = add_months(s, 1)
        out.append((s.strftime("%Y-%m"), s, e, e, True))
    out.append((current.strftime("%Y-%m"), current, now, now, False))
    return out


def metric_for(svc, month):
    """Hourly flag to use for a month (YYYY-MM), None before the first one."""
    found = None
    for first, metric in svc["metrics"]:
        if month >= first:
            found = metric
    return found


def query(q, label, at):
    """{service: value} for an instant query at the given time."""
    url = f"{PROMETHEUS_URL}/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": int(at.timestamp())})
    headers = {"Accept": "application/json", "User-Agent": "sla-exemption-action"}
    user, password = os.environ.get("PROMETHEUS_USERNAME", ""), os.environ.get("PROMETHEUS_PASSWORD", "")
    if user or password:
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.load(r)
    if payload.get("status") != "success":
        raise RuntimeError(f"Prometheus error: {payload.get('error', payload)}")
    result = {}
    for item in payload["data"]["result"]:
        service = item["metric"].get(label)
        if service:
            result[service] = float(item["value"][1])
    return result


def load_exemptions(service_type):
    recs = []
    for path in sorted(glob.glob(os.path.join(DATA_DIR, "*-sla-exemptions.jsonl"))):
        with open(path, encoding="utf-8") as fh:
            recs += [json.loads(l) for l in fh if l.strip()]
    return [r for r in recs if r.get("service_type") == service_type]


def same_as_existing(path, doc):
    """True when only computed_at differs, so unchanged full months are not rewritten."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as fh:
        old = json.load(fh)
    volatile = ("computed_at",)
    strip = lambda d: {k: v for k, v in d.items() if k not in volatile}
    return strip(old) == strip(doc)


def saved_hours(path, metric, field):
    """{service: hours} of a field already saved for a full month with the same metric, else {}. A month saved
    while it was still in progress, or a service saved without a count, is not included."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        old = json.load(fh)
    if not old.get("complete") or old.get("metric") != metric:
        return {}
    services = next((old[svc["key"]] for svc in SERVICES if svc["key"] in old), {})
    return {c: v[field] for c, v in services.items() if v.get(field) is not None}


def as_number(x):
    return int(x) if float(x).is_integer() else round(x, 3)


def configured_services(service_type):
    """Ids of this type listed in the service list. Only these are reported; anything else
    Prometheus returns (e.g. a retired service) is ignored."""
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)
    return {s["id"] for g in cfg["service_types"] if g["type"] == service_type for s in g["services"]}


def compute(svc, now):
    allowed = configured_services(svc["type"])
    exemptions = [r for r in load_exemptions(svc["type"]) if r["global_service"] in allowed or r["global_service"] == ALL]
    results_dir = os.path.join(RESULTS_DIR, svc["dir"])
    os.makedirs(results_dir, exist_ok=True)
    print(svc["type"])

    for label, start, end, at, complete in periods(now):
        rng = int((end - start).total_seconds())
        metric = metric_for(svc, label)
        if rng <= 0 or not metric:
            continue
        path = os.path.join(results_dir, f"{label}.json")
        q = f"count_over_time({metric}[{rng}s]) - sum_over_time({metric}[{rng}s])"
        raw = query(q, svc["label"], at)
        disputed = query(f"sum_over_time({svc['disputed']}[{rng}s])", svc["label"], at) if "disputed" in svc else {}
        if complete:
            raw.update(saved_hours(path, metric, "prometheus_breach_hours"))
            disputed.update(saved_hours(path, metric, "disputed_hours"))
        raw = {c: v for c, v in raw.items() if c in allowed}

        exempt, ids = {}, {}
        for r in exemptions:
            s = utc(r["start"])
            if start <= s < add_months(start, 1):
                for c in (sorted(allowed) if r["global_service"] == ALL else [r["global_service"]]):
                    exempt[c] = exempt.get(c, 0) + r["exemption_hours"]
                    ids.setdefault(c, []).append(r["issue"])

        services = {}
        for c in sorted(set(raw) | set(exempt)):
            b = raw.get(c)
            e = exempt.get(c, 0)
            services[c] = {
                "prometheus_breach_hours": None if b is None else as_number(b),
                "exempted_hours": e,
                "exemption_ids": sorted(ids.get(c, [])),
                "sla_breaches": None if b is None else as_number(max(0.0, b - e)),
            }
            if "disputed" in svc:
                services[c]["disputed_hours"] = as_number(disputed[c]) if c in disputed else None

        doc = {
            "month": label,
            "complete": complete,
            "period_start": iso(start),
            "period_end": iso(end),
            "computed_at": iso(now),
            "query": q,
            "query_time": iso(at),
            "metric": metric,
            svc["key"]: services,
        }
        if not complete or not same_as_existing(path, doc):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
        print(f"  {label}: " + ", ".join(f"{c}={v['sla_breaches']}" for c, v in services.items()))
    export_flat(svc)


def main():
    now = get_now()
    for svc in SERVICES:
        compute(svc, now)
    return 0


# ---------- flat export for Grafana (Infinity data source) and the results page ----------

def export_flat(svc):
    """Write sla.json, sla.csv (one row per month and service) and index.json (all months) in the service's folder."""
    key, column = svc["key"], svc["column"]
    results_dir = os.path.join(RESULTS_DIR, svc["dir"])
    os.makedirs(results_dir, exist_ok=True)
    hours = ["prometheus_breach_hours", "exempted_hours", "sla_breaches"] + (["disputed_hours"] if "disputed" in svc else [])
    fields = ["month", "month_start", column] + hours + ["complete", "query_time"]
    rows, months = [], []
    allowed = configured_services(svc["type"])
    for path in sorted(glob.glob(os.path.join(results_dir, "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc[key] = {c: v for c, v in doc[key].items() if c in allowed}
        months.append({k: doc.get(k) for k in ("month", "complete", "period_start", "period_end", "query_time")} |
                      {key: {c: {k: v.get(k) for k in hours}
                                  for c, v in sorted(doc[key].items())}})
        for c, v in sorted(doc[key].items()):
            rows.append({
                "month": doc["month"],
                "month_start": doc["period_start"],
                column: c,
                **{k: v.get(k) for k in hours},
                "complete": doc["complete"],
                "query_time": doc.get("query_time"),
            })
    with open(os.path.join(results_dir, "sla.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    with open(os.path.join(results_dir, "sla.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r[k] is None else str(r[k]).lower() if isinstance(r[k], bool) else r[k])
                        for k in fields})
    # Every month, including months Prometheus returned nothing for, for the results page.
    with open(os.path.join(results_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"months": months}, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print(f"Exported {len(rows)} rows to {results_dir}/sla.json and sla.csv, {len(months)} months to index.json")


if __name__ == "__main__":
    if "--export-only" in sys.argv:
        for service in SERVICES:
            export_flat(service)
        sys.exit(0)
    sys.exit(main())
