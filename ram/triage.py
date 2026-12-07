"""Ram's mail pre-sort: classify a day's threads against the triage doctrine (ISA ISC-32, D5).

    bin/jetos ram triage classify --mail-json FILE [--as-of YYYY-MM-DD]

    --mail-json FILE   [{threadId, id, sender, subject, snippet, date, labelIds}], written by the session from
                       the Gmail connector
    --as-of DATE       the day the rows are filed under (default: today in config.toml's timezone)

Ported from LifeOS's CosTriage.ts. Reads $JETOS_RAM_DIR/TriageDoctrine.md (see doctrine.py), appends one
proposal row per new thread to $JETOS_STATE_DIR/ram/triage/<date>.jsonl, and keeps one rollup row per day in
metrics.jsonl. A thread already filed that day keeps its first row, so re-runs are idempotent.

DRAFTS ONLY. This never sends, deletes, archives or labels anything, and it has no network code: it writes local
proposal rows and nothing else. A proposed label is a proposal. Any Gmail change happens in the session, under
the user's eye, and the drafts-only permission rules keep send and delete behind their approval (ISC-33).

It fails SAFE: a missing or unreadable doctrine puts every thread in needs-jet-decision, prints a loud warning,
and still exits 0, so the sit-down goes on with the user deciding.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c  # noqa: E402
import doctrine as d  # noqa: E402

COUNTS = (("no-action-file", "no_action"), ("needs-reply", "needs_reply"), ("needs-jet-decision", "needs_jet"),
          ("keep-inbox", "kept"))


def doctrine_path() -> str:
    return os.path.join(c.ram_dir(), "TriageDoctrine.md")


def triage_path(as_of: str) -> str:
    return os.path.join(c.state_dir(), "triage", f"{as_of}.jsonl")


def metrics_path() -> str:
    return os.path.join(c.state_dir(), "metrics.jsonl")


def load_doctrine(path: str) -> tuple:
    """(Doctrine, None) or (None, why it can't be used). Never raises."""
    if not os.path.exists(path):
        return None, f"doctrine file not found at {path}"
    try:
        with open(path, encoding="utf-8") as f:
            return d.load_text(f.read()), None
    except d.DoctrineError as e:
        return None, str(e)
    except Exception as e:
        return None, f"unreadable — {e}"


def read_jsonl(path: str) -> tuple:
    """(parsed rows, raw lines, count of lines that aren't JSON). Blank lines are skipped."""
    if not os.path.exists(path):
        return [], [], 0
    with open(path, encoding="utf-8") as f:
        raw = [line for line in f.read().split("\n") if line.strip()]
    rows, bad = [], 0
    for line in raw:
        try:
            rows.append(json.loads(line))
        except ValueError:
            bad += 1
    return rows, raw, bad


def upsert_metrics(row: dict, warnings: list) -> None:
    """Replace this date's rollup (collapsing any duplicates) and keep every other line, even unparseable ones."""
    _, raw, _ = read_jsonl(metrics_path())
    out, replaced = [], False
    for line in raw:
        try:
            parsed = json.loads(line)
        except ValueError:
            warnings.append(f"metrics.jsonl has an unparseable line; kept as it is: {line[:60]}")
            out.append(line)
            continue
        if isinstance(parsed, dict) and parsed.get("date") == row["date"]:
            if not replaced:
                out.append(c.compact_json(row))
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append(c.compact_json(row))
    c.atomic_write(metrics_path(), "\n".join(out) + "\n")


def text(value) -> str:
    return value if isinstance(value, str) else ""


def pad(value: str, width: int) -> str:
    clean = re.sub(r"\s+", " ", value).strip()
    return clean.ljust(width) if len(clean) <= width else clean[: width - 1] + "~"


def loud(lines: list, err) -> None:
    bar = "!" * 78
    print(bar, file=err)
    for line in lines:
        print(f"!! {line}", file=err)
    print(bar, file=err)


def classify_file(mail_path: str, as_of: str, out, err) -> None:
    if not os.path.exists(mail_path):
        raise c.RamError(f"mail JSON not found: {mail_path}")
    try:
        with open(mail_path, encoding="utf-8") as f:
            mail = json.load(f)
    except ValueError as e:
        raise c.RamError(f"mail JSON is not valid JSON ({mail_path}): {e}") from None
    except OSError as e:
        raise c.RamError(f"can't read mail JSON {mail_path}: {e}") from None
    if not isinstance(mail, list):
        raise c.RamError(f"mail JSON must be an array of threads: {mail_path}")

    path = doctrine_path()
    doc, problem = load_doctrine(path)
    if problem:
        loud(["RAM TRIAGE FAIL-SAFE: the doctrine can't be used", f"reason: {problem}", f"path:   {path}",
              "every thread is being classified needs-jet-decision.",
              "no mail was touched; fix the doctrine and run this again (re-runs are idempotent)."], err)
    else:
        for skipped in doc.skipped:
            print(f"⚠ doctrine: skipped defective {skipped}", file=err)
    rules = doc.rules if doc else []

    now = c.now_utc()
    ts = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
    day = triage_path(as_of)
    existing, _, bad = read_jsonl(day)
    existing = [r for r in existing if isinstance(r, dict)]
    seen = {r["threadId"] for r in existing if isinstance(r.get("threadId"), str)}
    warnings = [f"{day} has {bad} unparseable line(s); they're kept but not counted"] if bad else []

    fresh, dup, no_id = [], 0, 0
    for m in mail:
        if not isinstance(m, dict):
            no_id += 1
            continue
        thread = text(m.get("threadId")) or text(m.get("id"))
        if not thread:
            no_id += 1
            continue
        if thread in seen:
            dup += 1  # the first row for a thread wins for the day and is never rewritten
            continue
        seen.add(thread)
        cls, reason, label = d.classify(m, rules)
        row = {"ts": ts, "threadId": thread, "sender": text(m.get("sender")), "subject": text(m.get("subject")),
               "class": cls, "reason": reason}
        if label:
            row["proposed_label"] = label
        if cls == "needs-reply":
            row["draft_status"] = "pending"
        fresh.append(row)
    if no_id:
        warnings.append(f"{no_id} input row(s) had no threadId or id and were skipped")

    if fresh:
        c.append_lines(day, [c.compact_json(r) for r in fresh])
    elif not os.path.exists(day):
        c.append_lines(day, [])  # an empty day is still a triaged day

    # The sit-down updates rows in place (draft_status, draft_id). If a second row for a thread ever appears,
    # counting distinct threads, first wins, keeps the metrics honest.
    rows, counted = [], set()
    for r in existing + fresh:
        tid = r.get("threadId") if isinstance(r.get("threadId"), str) else ""
        if tid:
            if tid in counted:
                continue
            counted.add(tid)
        rows.append(r)
    metrics = {"date": as_of, "triaged": len(rows)}
    for cls, key in COUNTS:
        metrics[key] = sum(1 for r in rows if r.get("class") == cls)
    upsert_metrics(metrics, warnings)

    print(f"RAM TRIAGE — {as_of}", file=out)
    if doc:
        print(f"doctrine: v{doc.version} ({doc.mode}) — {len(doc.rules)} rule(s)", file=out)
    else:
        print(f"doctrine: FAIL-SAFE — unusable ({problem}); all threads -> needs-jet-decision", file=out)
    print(f"input:    {len(mail)} thread(s) — {len(fresh)} new, {dup} already triaged today"
          + (f", {no_id} skipped (no id)" if no_id else ""), file=out)
    print(f"state:    {day}", file=out)
    print("", file=out)
    print("counts (day totals)", file=out)
    for cls, key in COUNTS:
        print(f"  {cls.ljust(18)}  {str(metrics[key]).rjust(4)}", file=out)
    print("  --------------------------", file=out)
    print(f"  triaged             {str(metrics['triaged']).rjust(4)}", file=out)
    print("", file=out)
    fresh_ids = {r["threadId"] for r in fresh}
    queue = [r for r in rows if r.get("class") in ("needs-reply", "needs-jet-decision")]
    print(f"action queue — needs-reply + needs-jet-decision ({len(queue)})", file=out)
    if not queue:
        print("  (empty — nothing waiting on the user)", file=out)
    else:
        print(f"  {pad('', 1)} {pad('CLASS', 18)} {pad('THREAD', 14)} {pad('SENDER', 28)} {pad('SUBJECT', 34)} REASON",
              file=out)
        for r in queue:
            mark = "*" if r.get("threadId") in fresh_ids else " "
            print(f"  {mark} {pad(text(r.get('class')), 18)} {pad(text(r.get('threadId')), 14)} "
                  f"{pad(text(r.get('sender')), 28)} {pad(text(r.get('subject')), 34)} {text(r.get('reason'))}",
                  file=out)
        print("  (* = added this run; drafts are proposals only — nothing sent, labeled, or deleted)", file=out)
    for w in warnings:
        print(f"ram triage: warning: {w}", file=err)


def main(argv, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    args = list(argv)
    if not args or args[0] in ("help", "--help", "-h"):
        print(__doc__.split("\n\n")[1], file=out)
        return 0
    try:
        if args[0] != "classify":
            raise c.RamError(f'unknown command "{args[0]}". Use: bin/jetos ram triage classify --mail-json FILE')
        mail_path = as_of = None
        i = 1
        while i < len(args):
            if args[i] == "--mail-json" and i + 1 < len(args):
                mail_path, i = args[i + 1], i + 2
            elif args[i] == "--as-of" and i + 1 < len(args):
                as_of, i = args[i + 1], i + 2
            else:
                raise c.RamError(f'unknown argument "{args[i]}". Use: classify --mail-json FILE [--as-of DATE]')
        if not mail_path:
            raise c.RamError("classify needs --mail-json FILE")
        config = c.load_config()
        for warning in config["warnings"]:
            print(f"ram triage: {warning}", file=err)
        if as_of is None:
            as_of = c.today_in(config["timezone"])
        if not c.is_iso_date(as_of):
            raise c.RamError(f'--as-of must be a real YYYY-MM-DD date, got "{as_of}"')
        classify_file(mail_path, as_of, out, err)
    except c.RamError as e:
        print(f"ram triage: {e}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
