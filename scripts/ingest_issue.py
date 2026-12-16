#!/usr/bin/env python3
"""Apply an SLA exemption change submitted through a GitHub issue.

The issue body holds a JSON block with an "action":
  create  - add a new exemption (its id is the issue number)
  update  - replace the fields of exemption "id"
  delete  - remove exemption "id"
(An entry without "action" is treated as "create", for issues opened before edits existed.)
A create may carry "outage": the id of a planned outage that is over, recorded as this exemption
(from outages.html). Each outage can be transferred once; the field is kept by later updates.

Data lives in one JSON Lines file per year, chosen by the year of the start time:
  data/<year>-sla-exemptions.jsonl
data/index.json lists the yearly files so the web pages can find them.

Inputs (environment variables, set by the workflow):
  ISSUE_BODY, ISSUE_NUMBER, ISSUE_AUTHOR, ISSUE_AUTHOR_ASSOCIATION, ISSUE_CREATED_AT
Optional:
  CONFIG_PATH (default config/global-services.json)
  DATA_DIR    (default data)
  OUTAGES_DIR (default outages)
  RESULT_PATH (default ingest-result.md)  - Markdown posted back on the issue
  COMMIT_PATH (default ingest-commit.txt) - commit message for the workflow

Exit code 0 = applied (or nothing to do), 1 = rejected (reason in RESULT_PATH).
Standard library only.
"""
import glob
import json
import os
import re
import sys
from datetime import datetime, timezone

CONFIG_PATH = os.environ.get("CONFIG_PATH", "config/global-services.json")
DATA_DIR = os.environ.get("DATA_DIR", "data")
OUTAGES_DIR = os.environ.get("OUTAGES_DIR", "outages")
RESULT_PATH = os.environ.get("RESULT_PATH", "ingest-result.md")
COMMIT_PATH = os.environ.get("COMMIT_PATH", "ingest-commit.txt")
LEGACY_PATH = os.path.join(DATA_DIR, "sla-exemptions.jsonl")
YEAR_FILE_RE = re.compile(r"^(\d{4})-sla-exemptions\.jsonl$")

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ALLOWED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
ALL = "all"  # global_service value meaning "every service of service_type"
FIELD_KEYS = {"global_service", "service_type", "start", "end", "exemption_hours", "comment"}
ENTRY_KEYS = {"schema_version", "action", "id", "outage"} | FIELD_KEYS


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def year_path(year):
    return os.path.join(DATA_DIR, f"{year}-sla-exemptions.jsonl")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- storage ----------

def read_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_all():
    """Return {id: record} across all yearly files, plus the legacy single file if still present."""
    records = {}
    paths = sorted(glob.glob(os.path.join(DATA_DIR, "*-sla-exemptions.jsonl")))
    if os.path.exists(LEGACY_PATH):
        paths.insert(0, LEGACY_PATH)
    for path in paths:
        if path != LEGACY_PATH and not YEAR_FILE_RE.match(os.path.basename(path)):
            continue
        for rec in read_jsonl(path):
            records[rec["issue"]] = rec
    return records


def save_all(records):
    """Rewrite every yearly file from scratch, sorted by start time, and refresh data/index.json."""
    os.makedirs(DATA_DIR, exist_ok=True)
    by_year = {}
    for rec in records.values():
        by_year.setdefault(int(rec["start"][:4]), []).append(rec)

    for path in glob.glob(os.path.join(DATA_DIR, "*-sla-exemptions.jsonl")):
        m = YEAR_FILE_RE.match(os.path.basename(path))
        if m and int(m.group(1)) not in by_year:
            os.remove(path)
    if os.path.exists(LEGACY_PATH):
        os.remove(LEGACY_PATH)

    index = []
    for year in sorted(by_year):
        recs = sorted(by_year[year], key=lambda r: (r["start"], r["issue"]))
        write(year_path(year), "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in recs))
        index.append({"year": year, "path": year_path(year).replace(os.sep, "/"), "count": len(recs)})
    write(os.path.join(DATA_DIR, "index.json"), json.dumps({"files": index}, indent=2) + "\n")


def load_outages():
    """Return {id: record} of the planned outages (outages/<year>-outages.jsonl)."""
    records = {}
    for path in glob.glob(os.path.join(OUTAGES_DIR, "*-outages.jsonl")):
        if re.match(r"^\d{4}-outages\.jsonl$", os.path.basename(path)):
            for rec in read_jsonl(path):
                records[rec["issue"]] = rec
    return records


# ---------- parsing and validation ----------

def extract_entry(body):
    if "<!-- wis2-sla-exemption -->" not in body:
        raise ValueError("The issue does not contain the form marker. Please submit through the web pages.")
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
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def validate_fields(entry, cfg):
    errors = []
    services = {s["id"]: g["type"] for g in cfg["service_types"] for s in g["services"]}

    svc = entry.get("global_service")
    types = {g["type"] for g in cfg["service_types"]}
    if svc == ALL:
        # One exemption for every service of a type (e.g. all Global Caches).
        if entry.get("service_type") not in types:
            errors.append(f"`service_type` must be one of {', '.join(sorted(types))} when `global_service` is `{ALL}`.")
    elif svc not in services:
        errors.append(f"`global_service` `{svc}` is not in the configured list.")
    elif entry.get("service_type") != services[svc]:
        errors.append(f"`service_type` must be `{services[svc]}` for `{svc}`.")

    start = parse_time(entry.get("start"), "start", errors)
    end = parse_time(entry.get("end"), "end", errors)
    if start and end:
        if end <= start:
            errors.append("`end` must be after `start`.")
        if end > datetime.now(timezone.utc):
            errors.append("`end` must be in the past.")

    vf = cfg["duration_field"]
    val = entry.get("exemption_hours")
    if not isinstance(val, int) or isinstance(val, bool):
        errors.append("`exemption_hours` must be an integer.")
    elif not (vf["min"] <= val <= vf["max"]):
        errors.append(f"`exemption_hours` must be between {vf['min']} and {vf['max']}.")

    comment = entry.get("comment")
    if not isinstance(comment, str) or not comment.strip():
        errors.append("`comment` must be a non-empty text.")
    elif len(comment) > cfg["comment_max_length"]:
        errors.append(f"`comment` must be at most {cfg['comment_max_length']} characters.")

    return errors, start, end


def validate_outage(entry, records):
    """Check the "outage" of a create: an existing outage that is over, not yet transferred,
    with the same service, start and end as the exemption."""
    oid = entry["outage"]
    if not isinstance(oid, int) or isinstance(oid, bool):
        return ["`outage` must be the number of a planned outage."]
    out = load_outages().get(oid)
    if out is None:
        return [f"Planned outage #{oid} was not found."]
    errors = []
    if datetime.strptime(out["end"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) > datetime.now(timezone.utc):
        errors.append(f"Planned outage #{oid} is not over yet.")
    for k in ("global_service", "service_type", "start", "end"):
        if entry.get(k) != out[k]:
            errors.append(f"`{k}` must be `{out[k]}`, as in planned outage #{oid}.")
    done = [r["issue"] for r in records.values() if r.get("outage") == oid]
    if done:
        errors.append(f"Planned outage #{oid} has already been recorded as exemption #{done[0]}.")
    return errors


def fields_from(entry, start, end):
    return {
        "global_service": entry["global_service"],
        "service_type": entry["service_type"],
        "start": entry["start"],
        "end": entry["end"],
        "duration_minutes": int((end - start).total_seconds() // 60),
        "exemption_hours": entry["exemption_hours"],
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


# ---------- Global Cache SLA trigger ----------

def signal_global_cache(*recs):
    """Tell the workflow to recompute Global Cache SLA figures when a changed record is a Global Cache
    exemption starting on or after the 1st of the month six months ago (the recomputed window)."""
    now = datetime.now(timezone.utc)
    y, m = divmod(now.year * 12 + now.month - 1 - 6, 12)
    since = datetime(y, m + 1, 1, tzinfo=timezone.utc)
    hit = any(r and r.get("service_type") == "Global Cache" and
              datetime.strptime(r["start"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) >= since
              for r in recs)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"global_cache_sla={'true' if hit else 'false'}\n")
    return hit


# ---------- main ----------

def main():
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)

    issue = int(os.environ["ISSUE_NUMBER"])
    author = os.environ.get("ISSUE_AUTHOR", "")
    association = os.environ.get("ISSUE_AUTHOR_ASSOCIATION", "NONE")
    # Collaborators and the users listed in allowed_submitters (GitHub logins, case ignored) have the
    # same rights over exemptions. The login comes from GitHub, never from the issue body.
    allowed = {str(u).strip().lower() for u in cfg.get("allowed_submitters", [])}
    is_collaborator = association in ALLOWED_ASSOCIATIONS or author.lower() in allowed

    if cfg.get("require_collaborator", True) and not is_collaborator:
        write(RESULT_PATH, f"Sorry @{author}, only repository collaborators and allowed submitters can submit "
                           "SLA exemptions. Ask a maintainer to add you, then reopen this issue.")
        return 1

    try:
        entry = extract_entry(os.environ.get("ISSUE_BODY", ""))
    except ValueError as exc:
        return reject(str(exc))

    action = entry.get("action", "create")
    extra = set(entry) - ENTRY_KEYS
    if extra:
        return reject(f"Unexpected fields: {', '.join(sorted(extra))}.")
    if entry.get("schema_version") != 1:
        return reject("`schema_version` must be 1.")
    if action not in ("create", "update", "delete"):
        return reject("`action` must be create, update or delete.")

    records = load_all()
    migrated = os.path.exists(LEGACY_PATH)

    # Already applied? (the workflow can run again when an issue is edited or reopened)
    for rec in records.values():
        if rec["issue"] == issue or issue in rec.get("change_issues", []):
            write(RESULT_PATH, f"Issue #{issue} has already been applied. Nothing to do.")
            if migrated:
                save_all(records)
                write(COMMIT_PATH, "Split SLA exemptions into yearly files")
            return 0

    if action == "create":
        if "id" in entry:
            return reject("A new exemption must not carry an `id`.")
        errors, start, end = validate_fields(entry, cfg)
        if "outage" in entry:
            errors += validate_outage(entry, records)
        if errors:
            return reject(errors)
        rec = {"schema_version": 1, "issue": issue, **fields_from(entry, start, end),
               **({"outage": entry["outage"]} if "outage" in entry else {}),
               "submitted_by": author, "submitted_at": os.environ.get("ISSUE_CREATED_AT", "") or now_iso()}
        records[issue] = rec
        save_all(records)
        write(COMMIT_PATH, f"Add SLA exemption #{issue}")
        write(RESULT_PATH, f"Added to `{year_path(rec['start'][:4])}`:\n\n{show(rec)}")
        signal_global_cache(rec)
        return 0

    # update / delete
    if "outage" in entry:
        return reject("`outage` can only be given when the exemption is created.")
    target = entry.get("id")
    if not isinstance(target, int) or isinstance(target, bool):
        return reject("`id` must be the number of the exemption to change.")
    old = records.get(target)
    if old is None:
        return reject(f"Exemption #{target} was not found. It may already have been deleted.")
    if not is_collaborator and old.get("submitted_by") != author:
        return reject(f"Only collaborators, allowed submitters or the original submitter (@{old.get('submitted_by')}) can change #{target}.")

    if action == "delete":
        if set(entry) - {"schema_version", "action", "id"}:
            return reject("A delete request must only carry `schema_version`, `action` and `id`.")
        del records[target]
        save_all(records)
        write(COMMIT_PATH, f"Delete SLA exemption #{target} (issue #{issue})")
        write(RESULT_PATH, f"Deleted exemption #{target} from `{year_path(old['start'][:4])}`. It was:\n\n{show(old)}")
        signal_global_cache(old)
        return 0

    errors, start, end = validate_fields(entry, cfg)
    if errors:
        return reject(errors)
    new = {**old, **fields_from(entry, start, end),
           "updated_by": author, "updated_at": os.environ.get("ISSUE_CREATED_AT", "") or now_iso(),
           "change_issues": old.get("change_issues", []) + [issue]}
    records[target] = new
    save_all(records)
    moved = old["start"][:4] != new["start"][:4]
    write(COMMIT_PATH, f"Update SLA exemption #{target} (issue #{issue})")
    where = (f"moved from `{year_path(old['start'][:4])}` to `{year_path(new['start'][:4])}`" if moved
             else f"in `{year_path(new['start'][:4])}`")
    write(RESULT_PATH, f"Updated exemption #{target} ({where}):\n\n{show(new)}")
    signal_global_cache(old, new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
