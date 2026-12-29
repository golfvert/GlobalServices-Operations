# Global Services Operations

Pages on GitHub Pages, at `https://golfvert.github.io/GlobalServices-Operations/`, for WIS2 Global Services: recording SLA exemptions, showing monthly Global Cache and Global Broker SLA results, and announcing planned outages. Entries are stored as JSON Lines, one file per year.

- `index.html`: the form to add an exemption (also used to edit one).
- `manage.html`: the list of exemptions for a year, with a pen icon to edit and a bin icon to delete each entry.
- `sla-globalcache.html` and `sla-globalbroker.html`: monthly Global Cache and Global Broker SLA breaches.
- `outage.html` and `outages.html`: a separate app to announce, view and edit planned Global Service outages (see [Planned outages](#planned-outages)).

## How it works

1. **Add:** the user fills the form at `https://<owner>.github.io/<repo>/`: Global Service, description, start and end (UTC), and the exemption duration in whole hours. The page checks the fields (end after start, end in the past, whole number, text length).
2. **Edit:** on `manage.html`, the pen opens the same form, prefilled, at `index.html?edit=<id>&year=<year>`.
3. **Delete:** on `manage.html`, the bin asks for confirmation.
4. Each action opens a **prefilled GitHub issue** titled `[SLA Exemption] ...` (or `[SLA Exemption] update #id ...` / `delete #id ...`) whose body holds a JSON block with `"action": "create" | "update" | "delete"`. The user presses *Create*. No token ever lives in the pages.
5. `.github/workflows/ingest-sla-exemption.yml` runs on the issue. `scripts/ingest_issue.py` checks the request against `config/global-services.json`, updates the yearly files, commits, comments on the issue and closes it. If the request is invalid, it comments with the reasons and leaves the issue open; editing the issue re-runs the check.

The issue trail doubles as an audit log: who added, changed or deleted what, and when.

## Files

| Path | Purpose |
|---|---|
| `index.html` | Add or edit form (plain HTML/JS, no build step) |
| `manage.html` | List, edit and delete page |
| `sla-globalcache.html` | Monthly Global Cache SLA results page |
| `sla-globalbroker.html` | Monthly Global Broker SLA results page |
| `assets/` | Shared script and stylesheet |
| `config/global-services.json` | List of Global Services and form settings. Edit this to add or retire a service |
| `data/<year>-sla-exemptions.jsonl` | The data: one JSON object per line, in the file of the year the exemption **started** |
| `data/index.json` | List of yearly files (kept up to date by the workflow) |
| `scripts/ingest_issue.py` | Validation and update (Python standard library only) |
| `.github/workflows/ingest-sla-exemption.yml` | Runs the script on new or edited `[SLA Exemption]` issues |

## Record format (`data/2026-sla-exemptions.jsonl`)

```json
{"schema_version":1,"issue":12,"global_service":"fr-meteofrance-global-broker","service_type":"Global Broker","start":"2026-11-04T08:00:00Z","end":"2026-11-04T10:00:00Z","duration_minutes":120,"exemption_hours":2,"comment":"...","submitted_by":"login","submitted_at":"2026-11-03T16:02:11Z"}
```

- All times are UTC (ISO 8601 with `Z`).
- `issue` is the exemption's id: the number of the issue that created it. It never changes, even after edits.
- `global_service` can be `"all"`: one exemption for every service of `service_type` (e.g. a problem affecting all Global Caches). The form offers it as the first choice of each group ("All Global Caches", "All Global Brokers"…; the hours count once for each of those services). The SLA computation adds its hours to every configured Global Cache.
- `exemption_hours` is what the user typed; `duration_minutes` is computed from `start` and `end`.
- An exemption made from a planned outage (the shield on `outages.html`) also has `outage`: that outage's id. It is set only when the exemption is created and is kept by later edits. The outage must be over, not already transferred, and have the same `global_service`, `service_type`, `start` and `end`.
- After an edit the record also has `updated_by`, `updated_at` and `change_issues` (the issues that changed it). If an edit moves the start into another year, the record moves to that year's file.
- Each file is sorted by start time.
- An exemption that crosses into the next month (or year) is stored once, in the file of its start year; the monthly workflow should split it by `start`/`end`.

Reading it in the monthly workflow:

```python
import glob
import pandas as pd
df = pd.concat(pd.read_json(f, lines=True) for f in glob.glob("data/*-sla-exemptions.jsonl"))
```

## Setup

1. Copy these files to the root of the repository's default branch.
2. **Settings → Pages**: deploy from branch, default branch, `/ (root)`.
3. **Settings → Actions → General → Workflow permissions**: *Read and write permissions*.
4. If the site is on a custom domain, set `"repository": "owner/name"` in `config/global-services.json` (otherwise it is detected from `<owner>.github.io/<repo>`).
5. **Settings → General → Features**: keep *Issues* turned on.

If the default branch is protected against direct pushes, allow `github-actions[bot]` to bypass, or change the workflow to open a pull request instead.

## Settings in `config/global-services.json`

- `require_collaborator` (default `true`): only the repository owner, organisation members and collaborators are accepted; anyone else gets a rejection comment. Set to `false` to accept any GitHub user; people who are not collaborators can then only edit or delete their own entries.
- `allowed_submitters` (default `[]`): GitHub logins, e.g. `["alice", "bob"]` (case ignored), that may create, edit and delete any exemption like a collaborator, without being given write access to the repository. Only the owner and collaborators can change this list, since it lives on the default branch. Listed users cannot press *Run workflow* for the results page; the hourly run and the run after each Global Cache or Global Broker exemption cover it.
- `duration_field`: label, help text and allowed range (default 0 to 8784 hours) of the exemption duration.
- `comment_max_length`: maximum length of the description (default 2000).

## Global Service list

Taken from the WMO page "WIS 2.0 Global Services" (last update 28 October 2025), checked 3 December 2026: 4 Global Brokers, 6 Global Caches, 3 Global Discovery Catalogues, 2 Global Monitors. Check the identifiers against the WIS2 centre-ids you already use before going live.

## Monthly SLA breaches

`.github/workflows/service-sla.yml` runs `scripts/service_sla.py`, which computes, for each Global Cache, each Global Broker and each month:

```
sla_breaches = max(0, prometheus_breach_hours - exempted_hours)
```

- `prometheus_breach_hours` comes from the Global Broker Prometheus (`https://globalbroker.meteo.fr/prometheus`):
  `count_over_time(<flag>[R]) - sum_over_time(<flag>[R])`, where `<flag>` is the hourly flag below (1 = SLA met, 0 = breach).
  For a full month, the query is made at 00:00 UTC on the 1st of the next month with `R` = the month's length.
  For the current month, it is made "now" with `R` = time since the 1st at 00:00 UTC.
- `exempted_hours` is the sum of `exemption_hours` of the service's exemptions that **start** in that month.
- Only the services listed in `config/global-services.json` are reported; anything else Prometheus returns is ignored.
- The window is the 6 previous full months plus the current month so far. Older months are never rewritten.

| Service | Months | Hourly flag |
|---|---|---|
| Global Cache | Up to December 2026 | `wmo_wis2:scgc_cache_sla_met_combined_broad:1h` |
| Global Cache | From January 2027 | `wmo_wis2:scgc_sla_met:1h` |
| Global Broker | From December 2026 (partial: the flag was added at the end of the month) | `wmo_wis2:scgb_sla_met:1h` |

The two `sla_met` flags follow appendix A of the [Guide to WIS, Volume II](https://wmo-im.github.io/wis2-guide/guide/wis2-guide-APPROVED.html): an hour is met when both KPIs pass (cache completeness and downloads, or message completeness and connection). They are recording rules on the Prometheus server. The flag for each month is set in `SERVICES` in `scripts/service_sla.py`.

**Disputed hours (Global Brokers):** message completeness is measured against the highest count of any broker, so a broker that publishes too much can make the others fail. `disputed_hours` counts the breached hours where the counts alone cannot show who is right: the broker was connected and failed only message completeness, and no more than half of the connected brokers were within 5% of the highest count (e.g. two against two). It comes from `sum_over_time(wmo_wis2:scgb_sla_disputed:1h[R])`.

- Disputed hours are for information: they stay in `prometheus_breach_hours` and are never subtracted automatically.
- After investigation, if the low brokers were right or it cannot be settled, record an exemption for each of them with the number of disputed hours. Avoid "All Global Brokers" here: it could cancel unrelated breaches of the other brokers.
- The value is empty when Prometheus has no such flag for the month.

**Finished months:** once a full month has been saved, its `prometheus_breach_hours` and `disputed_hours` are kept, even when Prometheus no longer holds all of its hours. Exemption changes still update `exempted_hours` and `sla_breaches`. To count a month again, delete its file in the results folder and run the workflow: only do this while Prometheus still holds the whole month. Prometheus must therefore keep a little more than one month of data (`--storage.tsdb.retention.time`, for example `60d`; the default is only 15 days).

**Authentication:** the Prometheus requests use HTTP basic authentication with the repository secrets `USERNAME` and `PASSWORD` (*Settings → Secrets and variables → Actions*).

**When it runs:** every hour (5 minutes past, UTC; GitHub can delay scheduled runs by a few minutes), automatically after an exemption is created, edited or deleted, if it is a Global Cache or Global Broker exemption whose start (before or after an edit) is on or after the 1st of the month six months ago. It can also be run by hand from the Actions tab (*Compute monthly SLA breaches → Run workflow*).

**Output:** `results/global-cache/<YYYY-MM>.json` and `results/global-broker/<YYYY-MM>.json`, one file per month (in the Global Broker files, `caches` is called `brokers` and each broker also has `disputed_hours`):

```json
{
  "month": "2026-11", "complete": true,
  "period_start": "2026-11-01T00:00:00Z", "period_end": "2026-12-01T00:00:00Z",
  "computed_at": "2026-12-03T20:49:37Z", "query": "...", "query_time": "2026-12-01T00:00:00Z",
  "metric": "wmo_wis2:scgc_cache_sla_met_combined_broad:1h",
  "caches": {
    "jp-jma-global-cache": {"prometheus_breach_hours": 4, "exempted_hours": 3, "exemption_ids": [20], "sla_breaches": 1}
  }
}
```

`complete` is `false` for the current month. A full month's file is only rewritten when its numbers change.

### Results page and Grafana

Every run also rebuilds, in `results/global-cache/` and `results/global-broker/`:

| File | Use |
|---|---|
| `sla.json` | Grafana: one row per month and service (`month`, `month_start`, `global_cache` or `global_broker`, `prometheus_breach_hours`, `exempted_hours`, `sla_breaches`, `disputed_hours` for Global Brokers only, `complete`, `query_time`) |
| `sla.csv` | Same rows as CSV, for spreadsheets or Grafana |
| `index.json` | Every month, including months Prometheus returned no data for. Read by the results pages |

`python3 scripts/service_sla.py --export-only` rebuilds them without querying Prometheus.

**Results pages:** `sla-globalcache.html` and `sla-globalbroker.html` share `assets/sla-results.js` and `assets/sla-results.css`. Each shows:

- **Month view:** status (complete or in progress), Prometheus query time, and per service the breached hours (with the disputed hours for Global Brokers), exempted hours and SLA breaches. Numbers are never added up across services.
- **Overview, last 12 months:** SLA breaches per service and month. Red above 14, light blue from 1 to 14, grey at 0, "·" when there is no data.
- **Last 12 months** (rolling, not a calendar year): number of faulty months (red cells) per service and its status: *To be terminated* (more than 6 faulty months), *To be suspended* (more than 3), otherwise *Satisfactory*. The current month counts as soon as it is above 14; months without data do not count as faulty.

**Refresh button:** *Refresh from Prometheus* opens the workflow on GitHub; press *Run workflow* there (collaborators only). The page checks for new results every 15 seconds and redraws itself when they arrive. The page cannot query Prometheus directly, because the password must stay in the repository secrets.

The thresholds are constants at the top of `assets/sla-results.js` (`RED_ABOVE`, `TERMINATE_ABOVE`, `SUSPEND_ABOVE`).

**Grafana** (Infinity data source plugin, `yesoreyeram-infinity-datasource`):

1. Add an Infinity data source (no authentication needed: the file is public on GitHub Pages).
2. In a panel query: *Type* `JSON`, *Parser* `Backend`, *Source* `URL`, *Method* `GET`,
   *URL* `https://golfvert.github.io/GlobalServices-Operations/results/global-cache/sla.json` (or `results/global-broker/sla.json`, where the column is `global_broker` instead of `global_cache`).
3. Columns: `month_start` as *Timestamp*, `global_cache` as *String*, `sla_breaches`, `prometheus_breach_hours` and `exempted_hours` as *Number*, `complete` as *Boolean*.
4. Monthly bar chart per cache: panel *Bar chart* (or *Time series* with bars), then the transformation *Grouping to matrix* with *Column* `global_cache`, *Row* `month_start`, *Cell value* `sla_breaches`. For a table, use *Table* with no transformation.

The Pages copy is refreshed about a minute after each run.

## Planned outages

A separate pair of pages, with its own list of authorised users, to announce planned outages of a Global Service.

- `outage.html`: the form to announce a planned outage (also used to edit one): Global Service, description, start and end (UTC). The duration is computed from start and end.
- `outages.html`: the list of outages for a year, with their status (*Planned*, *In progress*, *Over*), a pen icon to edit, a bin icon to delete and a shield icon to add the outage to the SLA exemptions. The pen is greyed out once the outage is over, and the shield until it is. The shield opens a prefilled `[SLA Exemption]` issue that records the outage as an SLA exemption, with the same Global Service, start and end, the description prefixed with `Planned outage #<n>:`, and the duration rounded up to whole hours but at most 4 (`EXEMPTION_MAX_HOURS` in `outages.html`). The hours can then be changed with the pen on `manage.html`. This issue is an ordinary exemption request, so it is checked against the exemption permissions, not `config/outage-submitters.json`. Once the exemption is recorded, the outage shows a link to it instead of the three icons: it can no longer be edited, deleted or transferred again (`ingest_outage.py` and `ingest_issue.py` refuse it). If that exemption is deleted, the outage can be transferred again.

It works like the exemptions: each action opens a prefilled GitHub issue titled `[Outage] ...` with a JSON block and the `<!-- wis2-outage -->` marker; `.github/workflows/ingest-outage.yml` runs `scripts/ingest_outage.py`, which updates the data, comments on the issue and closes it, or comments with the reasons and leaves it open.

**Who can submit:** `config/outage-submitters.json` links each GitHub login (case ignored) to a list of one or more Global Service ids from `config/global-services.json`:

```json
"submitters": {
  "golfvert": ["fr-meteofrance-global-broker"],
  "another-login": ["de-dwd-global-cache", "de-dwd-global-discovery-catalogue"]
}
```

A listed user can create, edit and delete any outage of the services they are linked to, and nothing else. A single id without a list is also accepted. This list is separate from the exemption permissions: being a collaborator or in `allowed_submitters` gives no right here. The form lists every Global Service; the check happens when the issue is processed, and a request for a service the author is not linked to is rejected with a comment. Only the owner and collaborators can change the list.

**Rules:**

- A new outage must start in the future: only planned outages can be recorded.
- An edit must leave the end in the future (an outage that is over can no longer be edited), and a changed start must also be in the future.
- An outage can be deleted at any time, unless it has been added to the SLA exemptions.

**Record format** (`outages/<year>-outages.jsonl`, in the file of the year the outage starts, sorted by start time; `outages/index.json` lists the files):

```json
{"schema_version":1,"issue":40,"global_service":"fr-meteofrance-global-broker","service_type":"Global Broker","start":"2027-01-10T08:00:00Z","end":"2027-01-10T10:00:00Z","duration_minutes":120,"comment":"...","submitted_by":"golfvert","submitted_at":"2026-12-15T16:02:11Z"}
```

As for exemptions, `issue` is the outage's id, and an edited record also has `updated_by`, `updated_at` and `change_issues`. Outages are not used in the SLA computation.
