#!/usr/bin/env python3
"""Apply a planned Global Service outage change submitted through a GitHub issue.

The issue body holds a JSON block with an "action":
  create  - add a new planned outage (its id is the issue number)
  update  - replace the fields of outage "id"
  delete  - remove outage "id"

Who may do what comes from config/outage-submitters.json: each GitHub login is linked to one or
more Global Services (a list, or a single id) and can only manage outages of those services. Repository collaborators get no
extra rights here.

Outages are planned: a new outage must start in the future. An edit must leave the outage
ending in the future, and a changed start must also be in the future.

Data lives in one JSON Lines file per year, chosen by the year of the start time:
  outages/<year>-outages.jsonl
outages/index.json lists the yearly files so the web pages can find them.

Inputs (environment variables, set by the workflow):
  ISSUE_BODY, ISSUE_NUMBER, ISSUE_AUTHOR, ISSUE_CREATED_AT
Optional:
  SERVICES_PATH    (default config/global-services.json)
  SUBMITTERS_PATH  (default config/outage-submitters.json)
  OUTAGES_DIR      (default outages)
  DATA_DIR         (default data) - SLA exemptions, read to find outages already transferred
  RESULT_PATH      (default ingest-result.md)  - Markdown posted back on the issue
  COMMIT_PATH      (default ingest-commit.txt) - commit message for the workflow
  NOW              override "now" (ISO 8601 UTC), for tests

Exit code 0 = applied (or nothing to do), 1 = rejected (reason in RESULT_PATH).
Standard library only.
"""
import glob
import json
import os
import re
import sys
from datetime import datetime, timezone

SERVICES_PATH = os.environ.get("SERVICES_PATH", "config/global-services.json")
SUBMITTERS_PATH = os.environ.get("SUBMITTERS_PATH", "config/outage-submitters.json")
OUTAGES_DIR = os.environ.get("OUTAGES_DIR", "outages")
DATA_DIR = os.environ.get("DATA_DIR", "data")
RESULT_PATH = os.environ.get("RESULT_PATH", "ingest-result.md")
COMMIT_PATH = os.environ.get("COMMIT_PATH", "ingest-commit.txt")
MARKER = "<!-- wis2-outage -->"
YEAR_FILE_RE = re.compile(r"^(\d{4})-outages\.jsonl$")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
FIELD_KEYS = {"global_service", "service_type", "start", "end", "comment"}
ENTRY_KEYS = {"schema_version", "action", "id"} | FIELD_KEYS


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def year_path(year):
    return os.path.join(OUTAGES_DIR, f"{year}-outages.jsonl").replace(os.sep, "/")


def utc(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def get_now():
    v = os.environ.get("NOW")
    return utc(v) if v else datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- storage ----------

def load_all():
    """Return {id: record} across all yearly files."""
    records = {}
    for path in sorted(glob.glob(os.path.join(OUTAGES_DIR, "*-outages.jsonl"))):
        if not YEAR_FILE_RE.match(os.path.basename(path)):
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = json.loads(line)
                    records[rec["issue"]] = rec
    return records


def transferred():
    """Return {outage id: exemption id} for the outages recorded as an SLA exemption (its "outage" field)."""
    out = {}
    for path in glob.glob(os.path.join(DATA_DIR, "*-sla-exemptions.jsonl")):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = json.loads(line)
                    if isinstance(rec.get("outage"), int):
                        out[rec["outage"]] = rec["issue"]
    return out


def save_all(records):
    """Rewrite every yearly file from scratch, sorted by start time, and refresh outages/index.json."""
    os.makedirs(OUTAGES_DIR, exist_ok=True)
    by_year = {}
    for rec in records.values():
        by_year.setdefault(int(rec["start"][:4]), []).append(rec)

    for path in glob.glob(os.path.join(OUTAGES_DIR, "*-outages.jsonl")):
        m = YEAR_FILE_RE.match(os.path.basename(path))
        if m and int(m.group(1)) not in by_year:
            os.remove(path)

    index = []
    for year in sorted(by_year):
        recs = sorted(by_year[year], key=lambda r: (r["start"], r["issue"]))
        write(year_path(year), "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in recs))
        index.append({"year": year, "path": year_path(year), "count": len(recs)})
    write(os.path.join(OUTAGES_DIR, "index.json"), json.dumps({"files": index}, indent=2) + "\n")


# ---------- parsing and validation ----------

def extract_entry(body):
    if MARKER not in body:
        raise ValueError("The issue does not contain the outage form marker. Please submit through the web pages.")
    m = re.search(r"```json\s*(\{.*?\})\s*```", body, re.S)
    if not m:
        raise ValueError("No JSON block found in the issue.")
    try:
        entry = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"The JSON block is not valid JSON: {exc}") from exc
    if not isinstance(entry, dict):
        raise ValueError("The JSON block must be an object.")
    return entry


def parse_time(value, name, errors):
    if not isinstance(value, str) or not ISO_RE.match(value):
        errors.append(f"`{name}` must be a UTC time like 2026-12-01T10:00:00Z.")
        return None
    return utc(value)


def services_text(ids):
    return ", ".join(f"`{s}`" for s in sorted(ids))


def validate_fields(entry, services, my_services, max_len, now, old=None):
    """Check the fields of a create (old is None) or update request."""
    errors = []
    svc = entry.get("global_service")
    if svc not in services:
        errors.append(f"`global_service` `{svc}` is not in the configured list.")
    elif svc not in my_services:
        errors.append(f"You can only manage outages of {services_text(my_services)}.")
    elif entry.get("service_type") != services[svc]:
        errors.append(f"`service_type` must be `{services[svc]}` for `{svc}`.")

    start = parse_time(entry.get("start"), "start", errors)
    end = parse_time(entry.get("end"), "end", errors)
    if start and end:
        if end <= start:
            errors.append("`end` must be after `start`.")
        if old is None or entry.get("start") != old["start"]:
            if start <= now:
                errors.append("`start` must be in the future: only planned outages can be recorded.")
        if old is not None and end <= now:
            errors.append("`end` must be in the future: an outage that is over can no longer be edited.")

    comment = entry.get("comment")
    if not isinstance(comment, str) or not comment.strip():
        errors.append("`comment` must be a non-empty text.")
    elif len(comment) > max_len:
        errors.append(f"`comment` must be at most {max_len} characters.")
    return errors, start, end


def fields_from(entry, start, end):
    return {
        "global_service": entry["global_service"],
        "service_type": entry["service_type"],
        "start": entry["start"],
        "end": entry["end"],
        "duration_minutes": int((end - start).total_seconds() // 60),
        "comment": entry["comment"].strip(),
    }


def reject(errors):
    if isinstance(errors, str):
        errors = [errors]
    write(RESULT_PATH, "The submission was rejected:\n\n" + "\n".join(f"- {e}" for e in errors) +
          "\n\nFix the JSON block (edit the issue) or start again from the web pages.")
    return 1


def show(rec):
    return f"```json\n{json.dumps(rec, ensure_ascii=False, indent=2)}\n```"


# ---------- main ----------

def main():
    with open(SERVICES_PATH, encoding="utf-8") as fh:
        services = {s["id"]: g["type"] for g in json.load(fh)["service_types"] for s in g["services"]}
    with open(SUBMITTERS_PATH, encoding="utf-8") as fh:
        scfg = json.load(fh)
    # login -> set of Global Service ids; a value can be a list of ids or a single id.
    submitters = {str(k).strip().lower(): {v} if isinstance(v, str) else set(v)
                  for k, v in scfg.get("submitters", {}).items()}
    max_len = scfg.get("comment_max_length", 2000)

    issue = int(os.environ["ISSUE_NUMBER"])
    author = os.environ.get("ISSUE_AUTHOR", "")  # set by GitHub, never taken from the issue body
    now = get_now()
    stamp = os.environ.get("ISSUE_CREATED_AT", "") or iso(now)

    my_services = submitters.get(author.lower())
    if not my_services:
        write(RESULT_PATH, f"Sorry @{author}, you are not listed in `config/outage-submitters.json`. "
                           "Ask a maintainer to link your GitHub account to your Global Service(s), then reopen this issue.")
        return 1

    try:
        entry = extract_entry(os.environ.get("ISSUE_BODY", ""))
    except ValueError as exc:
        return reject(str(exc))

    action = entry.get("action")
    extra = set(entry) - ENTRY_KEYS
    if extra:
        return reject(f"Unexpected fields: {', '.join(sorted(extra))}.")
    if entry.get("schema_version") != 1:
        return reject("`schema_version` must be 1.")
    if action not in ("create", "update", "delete"):
        return reject("`action` must be create, update or delete.")

    records = load_all()

    # Already applied? (the workflow can run again when an issue is edited or reopened)
    for rec in records.values():
        if rec["issue"] == issue or issue in rec.get("change_issues", []):
            write(RESULT_PATH, f"Issue #{issue} has already been applied. Nothing to do.")
            return 0

    if action == "create":
        if "id" in entry:
            return reject("A new outage must not carry an `id`.")
        errors, start, end = validate_fields(entry, services, my_services, max_len, now)
        if errors:
            return reject(errors)
        rec = {"schema_version": 1, "issue": issue, **fields_from(entry, start, end),
               "submitted_by": author, "submitted_at": stamp}
        records[issue] = rec
        save_all(records)
        write(COMMIT_PATH, f"Add planned outage #{issue}")
        write(RESULT_PATH, f"Added to `{year_path(rec['start'][:4])}`:\n\n{show(rec)}")
        return 0

    target = entry.get("id")
    if not isinstance(target, int) or isinstance(target, bool):
        return reject("`id` must be the number of the outage to change.")
    old = records.get(target)
    if old is None:
        return reject(f"Outage #{target} was not found. It may already have been deleted.")
    if old["global_service"] not in my_services:
        return reject(f"Outage #{target} is for `{old['global_service']}`; you can only manage outages of "
                      f"{services_text(my_services)}.")
    if target in transferred():
        return reject(f"Outage #{target} has been recorded as SLA exemption #{transferred()[target]}; "
                      "it can no longer be edited or deleted.")

    if action == "delete":
        if set(entry) - {"schema_version", "action", "id"}:
            return reject("A delete request must only carry `schema_version`, `action` and `id`.")
        del records[target]
        save_all(records)
        write(COMMIT_PATH, f"Delete planned outage #{target} (issue #{issue})")
        write(RESULT_PATH, f"Deleted outage #{target} from `{year_path(old['start'][:4])}`. It was:\n\n{show(old)}")
        return 0

    errors, start, end = validate_fields(entry, services, my_services, max_len, now, old)
    if errors:
        return reject(errors)
    new = {**old, **fields_from(entry, start, end), "updated_by": author, "updated_at": stamp,
           "change_issues": old.get("change_issues", []) + [issue]}
    records[target] = new
    save_all(records)
    moved = old["start"][:4] != new["start"][:4]
    write(COMMIT_PATH, f"Update planned outage #{target} (issue #{issue})")
    where = (f"moved from `{year_path(old['start'][:4])}` to `{year_path(new['start'][:4])}`" if moved
             else f"in `{year_path(new['start'][:4])}`")
    write(RESULT_PATH, f"Updated outage #{target} ({where}):\n\n{show(new)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
