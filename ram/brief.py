"""Ram's daily brief, assembled from local JSON plus the ledger and the punch list (ISA ISC-32, D5).

    bin/jetos ram brief assemble --calendar-json FILE [--mail-json FILE] [--as-of YYYY-MM-DD]
                                 [--horizon-days 90] [--no-mark] [--stdout-only]

    --calendar-json FILE  [{id, summary, start, end, attendees?, calendarId}] (or {"events": [...]}), written by
                          the session from the Calendar connector. start/end: a date, a date-time, or
                          {date}/{dateTime}
    --mail-json FILE      {triage_counts: {class: n}, needs_reply: [{threadId, sender, subject, draft_status}]};
                          the Inbox section is left out without it
    --no-mark             don't save ledger changes (new instances, pending -> surfaced)
    --stdout-only         print the brief without writing $JETOS_STATE_DIR/ram/brief-<date>.md

Ported from LifeOS's CosBrief.ts. Sections: must-attend today (more than one attendee, or interview, 1:1,
meeting, review or standup in the title), the rest of today's calendar, the prep radar (the same code as
`ledger due`), the punch list ($JETOS_RAM_DIR/PunchList.md: "Pulled Today" verbatim and the first 5 "Active"
items), Compass (only when $JETOS_COMPASS_DIR/compass.md exists, and then only its single most overdue goal or
area, or nothing when none is due: ISC-37), Captures (only when $JETOS_INBOX_DIR exists and phone captures are
waiting for triage: how many, then the oldest 3, each over 24 hours marked overdue; ISC-27), the inbox, and the
rules still waiting on a date. --as-of pins the
day, so a fixture run gives the same brief every time apart from its "Assembled" clock line. A date-time with no offset is read in config.toml's
timezone. Local only: nothing here calls an API.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "compass"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "inbox"))
import common as c  # noqa: E402
import jetos_compass  # noqa: E402
import jetos_inbox  # noqa: E402
import ledger as lg  # noqa: E402

MUST_ATTEND = re.compile(r"interview|1:1|meeting|review|standup", re.I)
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
TABLE_SEPARATOR = re.compile(r"\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*")
BULLET = re.compile(r"\s*(?:[-*+]|\d+\.)\s+")
RULE_LINE = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*")
HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*")


def punch_list_path() -> str:
    return os.path.join(c.ram_dir(), "PunchList.md")


def brief_path(as_of: str) -> str:
    return os.path.join(c.state_dir(), f"brief-{as_of}.md")


# ---- calendar -----------------------------------------------------------------------------------------

def endpoint(value):
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        if isinstance(value.get("dateTime"), str):
            return value["dateTime"]
        if isinstance(value.get("date"), str):
            return value["date"]
    return None


def instant(value: str, tz):
    """An aware datetime for an ISO 8601 date-time, or None. No offset means the configured timezone."""
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed


def clock(moment: dt.datetime) -> str:
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def attendee_count(raw) -> int:
    if isinstance(raw, list):
        return len(raw)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
        return max(0, int(raw))
    return 0


def normalize_event(raw, index: int, timezone: str) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    tz = c.zone(timezone)
    summary = raw["summary"].strip() if isinstance(raw.get("summary"), str) and raw["summary"].strip() \
        else "(untitled)"
    event = {"id": raw["id"] if isinstance(raw.get("id"), str) and raw["id"] else f"event-{index + 1}",
             "summary": summary, "attendees": attendee_count(raw.get("attendees")),
             "calendar": raw["calendarId"] if isinstance(raw.get("calendarId"), str) else ""}
    start_raw, end_raw = endpoint(raw.get("start")), endpoint(raw.get("end"))
    if start_raw and DATE_ONLY.fullmatch(start_raw):
        return {**event, "all_day": True, "day": start_raw, "sort": f"{start_raw}T00:00:00", "time": "all-day"}
    start = instant(start_raw, tz) if start_raw else None
    if start is None:
        label = f"unparsed time ({start_raw})" if start_raw else "no start time"
        return {**event, "all_day": False, "day": None, "sort": f"9999-{index:04d}", "time": label}
    end = instant(end_raw, tz) if end_raw else None
    local = start.astimezone(tz)
    label = clock(local) if end is None else f"{clock(local)}–{clock(end.astimezone(tz))}"
    utc = start.astimezone(dt.timezone.utc)
    return {**event, "all_day": False, "day": local.date().isoformat(),
            "sort": utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z", "time": label}


def must_attend(event: dict) -> bool:
    return event["attendees"] > 1 or bool(MUST_ATTEND.search(event["summary"]))


def event_line(event: dict, with_time: bool) -> str:
    details = []
    if event["attendees"] > 0:
        details.append(f"{event['attendees']} attendee{'' if event['attendees'] == 1 else 's'}")
    if event["calendar"]:
        details.append(event["calendar"])
    suffix = f" — {' · '.join(details)}" if details else ""
    return f"- **{event['time']}** {event['summary']}{suffix}" if with_time else f"- {event['summary']}{suffix}"


def event_group(events: list, empty: str) -> list:
    """Timed events in time order, then an All-day list."""
    timed = sorted((e for e in events if not e["all_day"]), key=lambda e: e["sort"])
    all_day = sorted((e for e in events if e["all_day"]), key=lambda e: c.collate_key(e["summary"]))
    lines = [event_line(e, True) for e in timed]
    if all_day:
        if timed:
            lines.append("")
        lines += ["**All-day**", ""] + [event_line(e, False) for e in all_day]
    return lines or [empty]


# ---- mail ---------------------------------------------------------------------------------------------

def count_value(value):
    """A triage count as a whole number, or None when it isn't one."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            number = float(value.strip() or "0")
        except ValueError:
            return None
        return int(number) if math.isfinite(number) else None
    return None


def inbox(mail) -> list:
    mail = mail if isinstance(mail, dict) else {}
    counts = mail.get("triage_counts") if isinstance(mail.get("triage_counts"), dict) else {}
    # The order the triage lane wrote is kept on purpose: re-sorting by volume would bury the urgent ones.
    pairs = [(k, n) for k, n in ((k, count_value(v)) for k, v in counts.items()) if n is not None]
    lines = [f"{' · '.join(f'{k} {n}' for k, n in pairs)} — {sum(n for _, n in pairs)} total" if pairs
             else "No triage counts supplied.", ""]
    needs = [x for x in mail["needs_reply"] if isinstance(x, dict)] if isinstance(mail.get("needs_reply"), list) else []
    if not needs:
        return lines + ["- Nothing waiting on a reply."]
    lines += [f"**Needs reply ({len(needs)})**", ""]
    for item in needs:
        def field(key, default):
            return item[key].strip() if isinstance(item.get(key), str) else default
        thread = f" `{item['threadId']}`" if isinstance(item.get("threadId"), str) and item["threadId"] else ""
        lines.append(f"- **{field('sender', 'unknown sender')}** — {field('subject', '(no subject)')} · "
                     f"draft: {field('draft_status', 'no draft')}{thread}")
    return lines


# ---- punch list ---------------------------------------------------------------------------------------

def section(markdown: str, heading: str):
    """(level, body lines) of the section with this heading, up to the next heading at its level or above."""
    lines = re.split(r"\r?\n", markdown)
    target = heading.strip().lower()
    start = level = None
    for i, line in enumerate(lines):
        m = HEADING.fullmatch(line)
        if m and re.sub(r"[:*_`]", "", m.group(2).strip().lower()) == target:
            start, level = i + 1, len(m.group(1))
            break
    if start is None:
        return None
    body = []
    for line in lines[start:]:
        m = re.match(r"(#{1,6})\s+", line)
        if m and len(m.group(1)) <= level:
            break
        body.append(line)
    while body and body[0].strip() == "":
        body.pop(0)
    while body and (body[-1].strip() == "" or RULE_LINE.fullmatch(body[-1])):
        body.pop()
    return level, body


def table_row(line: str) -> bool:
    return line.strip().startswith("|") and "|" in line[1:]


def cells(line: str) -> list:
    return [cell.strip() for cell in re.sub(r"^\||\|$", "", line.strip()).split("|")]


def first_items(body: list, limit: int) -> list:
    """The first items of a section, as bullets or as a table that keeps its header."""
    bullets = []
    for line in body:
        if BULLET.match(line):
            bullets.append(line.strip())
            if len(bullets) >= limit:
                break
    if bullets:
        return bullets
    sep = next((i for i, line in enumerate(body) if table_row(line) and TABLE_SEPARATOR.fullmatch(line)), -1)
    if sep > 0:
        rows = []
        for line in body[sep + 1:]:
            if not table_row(line):
                break
            if all(cell in ("", "—", "-") for cell in cells(line)):
                continue
            rows.append(line.strip())
            if len(rows) >= limit:
                break
        if rows:
            return [body[sep - 1].strip(), body[sep].strip(), *rows]
    return []


def punch_list(path: str) -> list:
    if not os.path.exists(path):
        return [f'- No punch list yet — create `{path}` with "Pulled Today" and "Active" sections.']
    try:
        with open(path, encoding="utf-8") as f:
            markdown = f.read()
    except OSError as e:
        return [f"- Punch list unreadable ({e}): {path}"]
    lines = ["**Pulled Today**", ""]
    pulled = section(markdown, "Pulled Today")
    if pulled is None:
        lines.append('- No "Pulled Today" section in PunchList.md.')
    else:
        lines += pulled[1] or ["- (section is empty)"]
    lines += ["", "**Active** (first 5)", ""]
    active = section(markdown, "Active")
    if active is None:
        lines.append('- No "Active" section in PunchList.md.')
    else:
        lines += first_items(active[1], 5) or ["- (no items)"]
    return lines


# ---- assembly -----------------------------------------------------------------------------------------

def read_json(path: str, label: str):
    full = os.path.abspath(path)
    if not os.path.exists(full):
        raise c.RamError(f"{label} not found: {full}")
    try:
        with open(full, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        raise c.RamError(f"{label} is not valid JSON ({e}): {full}") from None


def assemble(flags: dict, config: dict, as_of: str, ledger: dict) -> tuple:
    """(markdown, whether the ledger changed)."""
    calendar_path = c.flag_str(flags, "calendar-json")
    if not calendar_path:
        raise c.RamError("--calendar-json FILE is required")
    mail_path = c.flag_str(flags, "mail-json")
    horizon = max(0, c.flag_int(flags, "horizon-days", lg.DEFAULT_HORIZON_DAYS))
    raw = read_json(calendar_path, "calendar-json")
    if isinstance(raw, dict) and isinstance(raw.get("events"), list):
        raw = raw["events"]
    if not isinstance(raw, list):
        raise c.RamError('calendar-json must be an array of events (or {"events": [...]})')
    tz = config["timezone"]
    events = [normalize_event(e, i, tz) for i, e in enumerate(raw)]
    todays = [e for e in events if e["day"] in (as_of, None)]
    off_day = len(events) - len(todays)

    expansion = lg.expand(ledger, as_of, horizon)
    report = lg.due(ledger, as_of, mark=True)
    dirty = report["marked"] or bool(expansion["created"] or expansion["updated"])

    md = [f"# Ram's brief — {c.weekday_of(as_of)}, {as_of}", "",
          f"Assembled {c.now_in(tz)} · timezone {tz} · ready by {config['brief_ready_by']} · "
          f"quiet {config['quiet_start']}–{config['quiet_end']}", "",
          "## Must-attend today", ""]
    md += event_group([e for e in todays if must_attend(e)], "- Nothing that requires you specifically.")
    md += ["", "## Also on the calendar", ""]
    md += event_group([e for e in todays if not must_attend(e)], "- Clear.")
    if off_day:
        md += ["", f"_{off_day} event(s) in the feed fall outside {as_of} and were omitted._"]
    md += ["", "## Prep radar", ""]
    md += lg.render_due(report, empty_line="- Nothing coming up inside its lead time.")
    md += ["", "## Punch list", ""]
    md += punch_list(punch_list_path())
    md.append("")
    compass = jetos_compass.brief_lines(as_of)
    if compass:
        md += compass + [""]
    captures = jetos_inbox.brief_lines(c.now_utc())
    if captures:
        md += captures + [""]
    if mail_path:
        md += ["## Inbox", ""] + inbox(read_json(mail_path, "mail-json")) + [""]
    md += ["## Intake queue", ""]
    if not report["unconfirmed"]:
        md.append("- Nothing waiting on a date.")
    for rule in report["unconfirmed"]:
        shape = "MM-DD" if rule["recurrence"] == "annual" else "YYYY-MM-DD"
        md.append(f"- ⚠ date needed — **{rule['name']}** · confirm with "
                  f"`bin/jetos ram ledger set-date --id {rule['id']} --date {shape}`")
    md.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(md)).rstrip() + "\n", dirty


def main(argv, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    positional, flags = c.parse_args(list(argv))
    verb = positional[0] if positional else None
    if verb is None or verb == "help" or c.flag_bool(flags, "help"):
        print(__doc__.split("\n\n")[1], file=out)
        return 0
    try:
        if verb != "assemble":
            raise c.RamError(f'unknown verb "{verb}". Use: bin/jetos ram brief assemble --calendar-json FILE')
        config = c.load_config()
        for warning in config["warnings"]:
            print(f"ram brief: {warning}", file=err)
        as_of = c.resolve_as_of(flags, config)
        ledger = lg.load()
        markdown, dirty = assemble(flags, config, as_of, ledger)
        out.write(markdown)
        if dirty and not c.flag_bool(flags, "no-mark"):
            lg.save(ledger)
        if not c.flag_bool(flags, "stdout-only"):
            c.atomic_write(brief_path(as_of), markdown)
            print(f"\nram brief: wrote {brief_path(as_of)}", file=err)
    except c.RamError as e:
        print(f"ram brief: {e}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
