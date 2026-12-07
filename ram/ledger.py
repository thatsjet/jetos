"""Ram's commitments ledger: the dates the user is responsible for remembering, surfaced once their lead time arrives
(ISA ISC-32, D5). Ported from LifeOS's CosLedger.ts and the ledger half of cos-shared.ts.

    bin/jetos ram ledger init                                   create an empty ledger.json
    bin/jetos ram ledger list [--json]                          rules and their instances
    bin/jetos ram ledger add --id ID --name NAME [--date D] [--lead N] [--prep "a,b"]
                             [--recurrence annual|once|awareness]
    bin/jetos ram ledger set-date --id ID --date D              date an UNCONFIRMED rule, then expand
    bin/jetos ram ledger expand [--horizon-days 90] [--as-of YYYY-MM-DD]
    bin/jetos ram ledger due [--as-of D] [--only-new] [--no-mark] [--json]
    bin/jetos ram ledger done --rule ID --occurs YYYY-MM-DD
    bin/jetos ram ledger skip --rule ID --occurs YYYY-MM-DD

A rule is annual (MM-DD), once (YYYY-MM-DD) or awareness (never materialized). A rule with no date is
UNCONFIRMED and `due` says "date needed" until set-date gives it one. `expand` turns dated rules into instances
inside the horizon; `due` lists open instances whose lead time has arrived and flips them from pending to
surfaced. Every verb is idempotent and every write is atomic. The ledger lives in $JETOS_RAM_DIR, which is
The user's data: unlike LifeOS, `init` seeds no rules, because their commitments don't belong in this repo (D1).
"""
from __future__ import annotations

import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c  # noqa: E402

RECURRENCES = ("annual", "once", "awareness")
STATUSES = ("pending", "surfaced", "done", "skipped")
DEFAULT_HORIZON_DAYS = 90
OVERDUE_GRACE_DAYS = 30  # further past due than this, an open instance leaves the radar and counts as stale
RULE_ID = re.compile(r"[a-z0-9][a-z0-9-]*", re.I)


def ledger_path() -> str:
    return os.path.join(c.ram_dir(), "ledger.json")


def empty_ledger() -> dict:
    return {"rules": [], "instances": []}


# ---- load and save ------------------------------------------------------------------------------------

def load(path: str | None = None) -> dict:
    """The ledger, or an empty one when the file doesn't exist yet (nothing is written). A file that isn't
    valid JSON raises instead of being overwritten."""
    path = path or ledger_path()
    if not os.path.exists(path):
        return empty_ledger()
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except ValueError as e:
        raise c.RamError(f"ledger.json is not valid JSON ({e}). Refusing to overwrite it; fix {path}.") from None
    return normalize(raw, path)


def normalize(raw, path: str) -> dict:
    """Keep what's well-formed and drop what isn't, the way LifeOS read the same file."""
    if not isinstance(raw, dict):
        raise c.RamError(f"ledger.json must be a JSON object; fix {path}.")
    rules, instances = [], []
    for r in raw.get("rules") if isinstance(raw.get("rules"), list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"]:
            continue
        rules.append({
            "id": r["id"],
            "name": r["name"] if isinstance(r.get("name"), str) and r["name"] else r["id"],
            "date": r["date"] if isinstance(r.get("date"), str) and r["date"] else None,
            "lead_days": lead_days(r.get("lead_days")),
            "prep": [p for p in r["prep"] if isinstance(p, str)] if isinstance(r.get("prep"), list) else [],
            "recurrence": r["recurrence"] if r.get("recurrence") in RECURRENCES else "once",
        })
    known = {r["id"] for r in rules}
    seen = set()
    for i in raw.get("instances") if isinstance(raw.get("instances"), list) else []:
        if not isinstance(i, dict) or i.get("rule_id") not in known or not c.is_iso_date(i.get("occurs_on")):
            continue
        key = (i["rule_id"], i["occurs_on"])
        if key in seen:
            continue
        seen.add(key)
        instances.append({
            "rule_id": i["rule_id"],
            "occurs_on": i["occurs_on"],
            "surface_from": i["surface_from"] if c.is_iso_date(i.get("surface_from")) else i["occurs_on"],
            "status": i["status"] if i.get("status") in STATUSES else "pending",
        })
    return {"rules": rules, "instances": instances}


def lead_days(value) -> int:
    """A finite JSON number truncated to a whole day count of at least 0; anything else is 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    return max(0, int(value))


def save(ledger: dict, path: str | None = None) -> None:
    """Sorted and atomic. Refuses to write a ledger that breaks its own shape, so a bug can't corrupt the user's dates."""
    rules = sorted(ledger["rules"], key=lambda r: c.collate_key(r["id"]))
    instances = sorted(ledger["instances"], key=lambda i: (i["occurs_on"], c.collate_key(i["rule_id"])))
    ids = [r["id"] for r in rules]
    if len(set(ids)) != len(ids):
        raise c.RamError(f"refusing to save: duplicate rule ids in {ids}")
    for r in rules:
        if r["recurrence"] not in RECURRENCES or not isinstance(r["lead_days"], int) or r["lead_days"] < 0:
            raise c.RamError(f"refusing to save: rule {r['id']!r} has a bad recurrence or lead_days")
    for i in instances:
        if i["status"] not in STATUSES or i["rule_id"] not in ids or not c.is_iso_date(i["occurs_on"]):
            raise c.RamError(f"refusing to save: instance {i} has a bad status, rule or date")
    c.atomic_write(path or ledger_path(),
                   json.dumps({"rules": rules, "instances": instances}, indent=2, ensure_ascii=False) + "\n")


def find_rule(ledger: dict, rule_id: str):
    return next((r for r in ledger["rules"] if r["id"] == rule_id), None)


def find_instance(ledger: dict, rule_id: str, occurs_on: str):
    return next((i for i in ledger["instances"] if i["rule_id"] == rule_id and i["occurs_on"] == occurs_on), None)


# ---- engine -------------------------------------------------------------------------------------------

def expand(ledger: dict, as_of: str, horizon_days: int = DEFAULT_HORIZON_DAYS) -> dict:
    """Materialize the next occurrence of every dated, non-awareness rule inside the horizon. Idempotent: an
    instance is never duplicated and its status is never touched; only surface_from follows a changed lead."""
    result = {"created": [], "updated": [], "skipped": []}
    horizon_end = c.add_days(as_of, horizon_days)
    for rule in ledger["rules"]:
        if rule["date"] is None:
            continue
        if rule["recurrence"] == "awareness":
            result["skipped"].append((rule["id"], "awareness rule — no instances materialized"))
            continue
        if rule["recurrence"] == "annual":
            if not c.is_month_day(rule["date"]):
                result["skipped"].append((rule["id"], f'annual rule needs an MM-DD date, got "{rule["date"]}"'))
                continue
            occurs_on = c.next_annual(rule["date"], as_of)
        else:
            if not c.is_iso_date(rule["date"]):
                result["skipped"].append((rule["id"],
                                          f'one-shot rule needs a YYYY-MM-DD date, got "{rule["date"]}"'))
                continue
            occurs_on = rule["date"]
        if occurs_on > horizon_end:
            result["skipped"].append((rule["id"],
                                      f"next occurrence {occurs_on} is beyond the {horizon_days}-day horizon"))
            continue
        surface_from = c.add_days(occurs_on, -rule["lead_days"])
        existing = find_instance(ledger, rule["id"], occurs_on)
        if existing:
            if existing["surface_from"] != surface_from:
                existing["surface_from"] = surface_from
                result["updated"].append(existing)
            continue
        created = {"rule_id": rule["id"], "occurs_on": occurs_on, "surface_from": surface_from, "status": "pending"}
        ledger["instances"].append(created)
        result["created"].append(created)
    return result


def due(ledger: dict, as_of: str, mark: bool = True, only_new: bool = False,
        grace_days: int = OVERDUE_GRACE_DAYS) -> dict:
    """Open instances whose surface_from has arrived, plus the rules still waiting on a date. Pending items flip
    to surfaced when mark is true; surfaced items keep showing, so a second run the same day still has them."""
    items, stale = [], []
    for inst in ledger["instances"]:
        if inst["status"] in ("done", "skipped") or (only_new and inst["status"] != "pending"):
            continue
        if as_of < inst["surface_from"]:
            continue
        rule = find_rule(ledger, inst["rule_id"])
        if rule is None:
            continue
        days_out = c.days_between(as_of, inst["occurs_on"])
        item = {"rule": rule, "instance": inst, "days_out": days_out,
                "newly_surfaced": inst["status"] == "pending", "overdue": days_out < 0}
        (stale if days_out < -grace_days else items).append(item)
    items.sort(key=lambda i: (i["instance"]["occurs_on"], c.collate_key(i["rule"]["id"])))
    stale.sort(key=lambda i: i["instance"]["occurs_on"])
    marked = False
    if mark:
        for item in items:
            if item["instance"]["status"] == "pending":
                item["instance"]["status"] = "surfaced"
                marked = True
    unconfirmed = sorted((r for r in ledger["rules"] if r["date"] is None and r["recurrence"] != "awareness"),
                         key=lambda r: c.collate_key(r["id"]))
    return {"as_of": as_of, "items": items, "unconfirmed": unconfirmed, "stale": stale, "marked": marked}


def render_due(report: dict, include_unconfirmed: bool = False, include_prep: bool = True,
               empty_line: str = "- Nothing on the radar.") -> list:
    """One renderer, so `ledger due` and the brief's prep radar always agree."""
    lines = []
    for item in report["items"]:
        inst = item["instance"]
        when = (f"OVERDUE — was {inst['occurs_on']} ({c.relative_days(item['days_out'])})" if item["overdue"]
                else f"{inst['occurs_on']} · {c.relative_days(item['days_out'])}")
        lines.append(f"- **{item['rule']['name']}** — {when}{' · new' if item['newly_surfaced'] else ''}")
        if include_prep:
            lines += [f"  - [ ] {p}" for p in item["rule"]["prep"]]
    if include_unconfirmed:
        for r in report["unconfirmed"]:
            lines.append(f"- ⚠ date needed — **{r['name']}** (`{r['id']}`, {r['recurrence']}, lead {r['lead_days']}d)")
    if report["stale"]:
        ids = ", ".join(f"{s['rule']['id']}@{s['instance']['occurs_on']}" for s in report["stale"])
        lines.append(f"- {len(report['stale'])} stale item(s) past the grace window — close with done/skip: {ids}")
    return lines or [empty_line]


# ---- cli ----------------------------------------------------------------------------------------------

def normalize_date(raw: str, recurrence: str, rule_id: str):
    """A rule date checked against its recurrence; annual YYYY-MM-DD is cut to MM-DD. '', none, null clear it."""
    value = raw.strip()
    if value == "" or value.lower() in ("none", "null"):
        return None
    if recurrence == "annual":
        if c.is_month_day(value):
            return value
        if c.is_iso_date(value):
            return value[5:]
        raise c.RamError(f'rule "{rule_id}" is annual, so --date must be MM-DD (or YYYY-MM-DD, which is cut to '
                         f'MM-DD). Got "{value}"')
    if recurrence == "awareness":
        if c.is_month_day(value) or c.is_iso_date(value):
            return value
        raise c.RamError(f'rule "{rule_id}" is awareness, so --date must be MM-DD or YYYY-MM-DD. Got "{value}"')
    if c.is_iso_date(value):
        return value
    raise c.RamError(f'rule "{rule_id}" is a one-shot, so --date must be YYYY-MM-DD. Got "{value}"')


def describe_rule(r: dict) -> str:
    prep = f" · prep: {', '.join(r['prep'])}" if r["prep"] else ""
    return (f"{r['id'].ljust(16)} {(r['date'] or 'UNCONFIRMED').ljust(12)} {r['recurrence'].ljust(10)} "
            f"lead {str(r['lead_days']).rjust(2)}d  {r['name']}{prep}")


def describe_instance(inst: dict, ledger: dict, as_of: str) -> str:
    rule = find_rule(ledger, inst["rule_id"])
    rel = c.relative_days(c.days_between(as_of, inst["occurs_on"]))
    return (f"{inst['occurs_on']}  {inst['status'].ljust(9)} surfaces {inst['surface_from']}  "
            f"{rule['name'] if rule else inst['rule_id']} ({rel})")


def report_expansion(result: dict, horizon_days: int, out, focus: str | None = None) -> None:
    if not result["created"] and not result["updated"]:
        print(f"  No new instances inside the {horizon_days}-day horizon.", file=out)
    for i in result["created"]:
        print(f"  + {i['rule_id']} -> {i['occurs_on']} (surfaces {i['surface_from']})", file=out)
    for i in result["updated"]:
        print(f"  ~ {i['rule_id']} -> {i['occurs_on']} (surface_from recomputed to {i['surface_from']})", file=out)
    for rule_id, reason in result["skipped"]:
        if focus is None or rule_id == focus:
            print(f"  · {rule_id}: {reason}", file=out)


def required(flags: dict, name: str) -> str:
    value = c.flag_str(flags, name)
    if not value:
        raise c.RamError(f"--{name} is required")
    return value


def cmd_init(out) -> None:
    path = ledger_path()
    if os.path.exists(path):
        ledger = load()
        print(f"Ledger already exists — left untouched: {path}", file=out)
        print(f"  {len(ledger['rules'])} rule(s), {len(ledger['instances'])} instance(s)", file=out)
        return
    save(empty_ledger())
    print(f"Created {path} with no rules. Add one: bin/jetos ram ledger add --id ID --name NAME --date D", file=out)


def cmd_list(flags: dict, as_of: str, out) -> None:
    ledger = load()
    if c.flag_bool(flags, "json"):
        print(json.dumps(ledger, indent=2, ensure_ascii=False), file=out)
        return
    exists = os.path.exists(ledger_path())
    print(f"Ledger: {ledger_path()}{'' if exists else '  (not created yet: bin/jetos ram ledger init)'}", file=out)
    print(file=out)
    print(f"RULES ({len(ledger['rules'])})", file=out)
    if not ledger["rules"]:
        print("  (none)", file=out)
    for r in ledger["rules"]:
        print(f"  {describe_rule(r)}", file=out)
    print(file=out)
    print(f"INSTANCES ({len(ledger['instances'])})", file=out)
    if not ledger["instances"]:
        print("  (none — run `expand` after dating a rule)", file=out)
    for inst in sorted(ledger["instances"], key=lambda i: i["occurs_on"]):
        print(f"  {describe_instance(inst, ledger, as_of)}", file=out)


def cmd_add(flags: dict, out) -> None:
    rule_id = required(flags, "id")
    if not RULE_ID.fullmatch(rule_id):
        raise c.RamError(f'--id must be letters, digits and dashes, got "{rule_id}"')
    name = required(flags, "name")
    recurrence = (c.flag_str(flags, "recurrence") or "once").strip().lower()
    if recurrence not in RECURRENCES:
        raise c.RamError(f'--recurrence must be one of {" | ".join(RECURRENCES)}, got "{recurrence}"')
    raw_date = c.flag_str(flags, "date")
    date = None if raw_date is None else normalize_date(raw_date, recurrence, rule_id)
    prep = [p.strip() for p in (c.flag_str(flags, "prep") or "").split(",") if p.strip()]
    candidate = {"id": rule_id, "name": name, "date": date, "lead_days": max(0, c.flag_int(flags, "lead", 0)),
                 "prep": prep, "recurrence": recurrence}
    ledger = load()
    existing = find_rule(ledger, rule_id)
    if existing:
        if existing == candidate:
            print(f'Rule "{rule_id}" already present and identical — nothing to do.', file=out)
            return
        raise c.RamError(f'rule "{rule_id}" already exists with different values. Use set-date to change its date, '
                         "or pick another --id.")
    ledger["rules"].append(candidate)
    save(ledger)
    print("Added rule:", file=out)
    print(f"  {describe_rule(candidate)}", file=out)
    if date is None and recurrence != "awareness":
        print('  (UNCONFIRMED — it will show in `due` as "⚠ date needed")', file=out)


def cmd_set_date(flags: dict, as_of: str, horizon: int, out) -> None:
    rule_id = required(flags, "id")
    raw_date = required(flags, "date")
    ledger = load()
    rule = find_rule(ledger, rule_id)
    if rule is None:
        raise c.RamError(f'no rule with id "{rule_id}". Run `bin/jetos ram ledger list` to see what exists.')
    previous = rule["date"]
    rule["date"] = normalize_date(raw_date, rule["recurrence"], rule_id)
    result = expand(ledger, as_of, horizon)
    save(ledger)
    if previous == rule["date"]:
        print(f'Rule "{rule_id}" date unchanged ({rule["date"] or "UNCONFIRMED"}).', file=out)
    else:
        print(f'Rule "{rule_id}" date: {previous or "UNCONFIRMED"} -> {rule["date"] or "UNCONFIRMED"}', file=out)
    report_expansion(result, horizon, out, focus=rule_id)


def cmd_expand(as_of: str, horizon: int, out) -> None:
    ledger = load()
    result = expand(ledger, as_of, horizon)
    save(ledger)
    print(f"Expanded as of {as_of} over a {horizon}-day horizon.", file=out)
    report_expansion(result, horizon, out)


def cmd_due(flags: dict, as_of: str, out) -> None:
    ledger = load()
    report = due(ledger, as_of, mark=not c.flag_bool(flags, "no-mark"), only_new=c.flag_bool(flags, "only-new"))
    if c.flag_bool(flags, "json"):
        print(json.dumps({
            "as_of": report["as_of"],
            "items": [{"rule_id": i["rule"]["id"], "name": i["rule"]["name"],
                       "occurs_on": i["instance"]["occurs_on"], "surface_from": i["instance"]["surface_from"],
                       "days_out": i["days_out"], "overdue": i["overdue"], "newly_surfaced": i["newly_surfaced"],
                       "prep": i["rule"]["prep"]} for i in report["items"]],
            "unconfirmed": [{"rule_id": r["id"], "name": r["name"], "recurrence": r["recurrence"],
                             "lead_days": r["lead_days"]} for r in report["unconfirmed"]],
            "stale": [{"rule_id": s["rule"]["id"], "occurs_on": s["instance"]["occurs_on"]} for s in report["stale"]],
        }, indent=2, ensure_ascii=False), file=out)
    else:
        print(f"Due as of {as_of}", file=out)
        print(file=out)
        for line in render_due(report, include_unconfirmed=True):
            print(line, file=out)
    if report["marked"]:
        save(ledger)


def cmd_close(flags: dict, status: str, out) -> None:
    rule_id = required(flags, "rule")
    occurs = required(flags, "occurs")
    if not c.is_iso_date(occurs):
        raise c.RamError(f'--occurs must be YYYY-MM-DD, got "{occurs}"')
    ledger = load()
    if find_rule(ledger, rule_id) is None:
        raise c.RamError(f'no rule with id "{rule_id}"')
    inst = find_instance(ledger, rule_id, occurs)
    if inst is None:
        known = ", ".join(i["occurs_on"] for i in ledger["instances"] if i["rule_id"] == rule_id)
        raise c.RamError(f'no instance for rule "{rule_id}" on {occurs}. Known dates: {known or "(none — run expand)"}')
    if inst["status"] == status:
        print(f"{rule_id} @ {occurs} is already {status} — nothing to do.", file=out)
        return
    previous, inst["status"] = inst["status"], status
    save(ledger)
    print(f"{rule_id} @ {occurs}: {previous} -> {status}", file=out)


VERBS = ("init", "list", "add", "set-date", "expand", "due", "done", "skip")


def main(argv, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    positional, flags = c.parse_args(list(argv))
    verb = positional[0] if positional else None
    if verb is None or verb == "help" or c.flag_bool(flags, "help"):
        print(__doc__.split("\n\n")[1], file=out)
        return 0
    try:
        if verb not in VERBS:
            raise c.RamError(f'unknown verb "{verb}". Verbs: {", ".join(VERBS)}')
        config = c.load_config()
        for warning in config["warnings"]:
            print(f"ram ledger: {warning}", file=err)
        as_of = c.resolve_as_of(flags, config)
        horizon = max(0, c.flag_int(flags, "horizon-days", DEFAULT_HORIZON_DAYS))
        if verb == "init":
            cmd_init(out)
        elif verb == "list":
            cmd_list(flags, as_of, out)
        elif verb == "add":
            cmd_add(flags, out)
        elif verb == "set-date":
            cmd_set_date(flags, as_of, horizon, out)
        elif verb == "expand":
            cmd_expand(as_of, horizon, out)
        elif verb == "due":
            cmd_due(flags, as_of, out)
        else:
            cmd_close(flags, "done" if verb == "done" else "skipped", out)
    except c.RamError as e:
        print(f"ram ledger: {e}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
