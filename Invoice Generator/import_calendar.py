"""Import jobs from a Google Calendar export (.ics) into CSV files for the invoice workbook.

How a calendar event is treated:
  * Job      -> the event description has a "Fee: <amount>" line. Optional "Client: <name>" line.
  * Skipped  -> a "Client:" line but no valid fee, or not a job at all (no Fee/Client lines).
Every skipped event (and every warning) is written to output/import_log.csv.

Run:  python import_calendar.py
"""
import csv
import re
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

# --- Settings -------------------------------------------------------------
INPUT_FILE = Path("input/calendar.ics")
OUTPUT_DIR = Path("output")
START_SEQ = 1          # first invoice sequence number; set to (last Seq in workbook + 1) for a new import
# --------------------------------------------------------------------------

FEE_RE = re.compile(r"^\s*fee\s*:\s*(.*?)\s*$", re.IGNORECASE)
CLIENT_RE = re.compile(r"^\s*client\s*:\s*(.*?)\s*$", re.IGNORECASE)


def unescape(text):
    """Undo iCalendar TEXT escaping (backslash-n, backslash-comma, etc.)."""
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_events(path):
    """Return a list of dicts (one per VEVENT) with unfolded, unescaped properties."""
    if not path.exists():
        sys.exit(f"Input file not found: {path}")
    raw = path.read_text(encoding="utf-8-sig")
    if "BEGIN:VCALENDAR" not in raw:
        sys.exit(f"{path} does not look like an .ics calendar export (no BEGIN:VCALENDAR).")

    lines = []
    for line in raw.splitlines():          # unfold: a line starting with space/tab continues the previous one
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)

    events, current = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            current[key.split(";")[0].upper()] = value
    return events


def event_date(value):
    """DTSTART like 20260905 or 20260905T140000 (local time assumed) -> date."""
    return datetime.strptime(value[:8], "%Y%m%d").date()


def parse_fee(text):
    """'$1,250.00' / '350' -> Decimal; returns None if it is not a valid non-negative amount."""
    cleaned = re.sub(r"(?i)usd|\$|,|\s", "", text)
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    return amount if amount >= 0 else None


def main():
    events = read_events(INPUT_FILE)
    jobs, log = [], []
    seq = START_SEQ

    for ev in sorted(events, key=lambda e: e.get("DTSTART", "")):
        uid = ev.get("UID", "")
        title = unescape(ev.get("SUMMARY", "")).strip()
        try:
            day = event_date(ev["DTSTART"])
        except (KeyError, ValueError):
            log.append([uid, "", title, "Skipped", "Missing or unreadable start date"])
            continue

        fee_text = client = None
        for line in unescape(ev.get("DESCRIPTION", "")).split("\n"):
            if fee_text is None and FEE_RE.match(line):
                fee_text = FEE_RE.match(line).group(1)
            if client is None and CLIENT_RE.match(line):
                client = CLIENT_RE.match(line).group(1)

        if fee_text is None:
            reason = "Client present but Fee line is missing" if client else "Not a job (no Fee or Client line)"
            log.append([uid, day.isoformat(), title, "Skipped", reason])
            continue
        fee = parse_fee(fee_text)
        if fee is None:
            log.append([uid, day.isoformat(), title, "Skipped", f"Invalid fee: '{fee_text}'"])
            continue

        if not client:
            client = "UNASSIGNED"
            log.append([uid, day.isoformat(), title, "Warning", "Imported without a Client line (set to UNASSIGNED)"])
        if "RRULE" in ev:
            log.append([uid, day.isoformat(), title, "Warning", "Recurring event: only the first occurrence is imported"])

        jobs.append([uid, day.isoformat(), title, client, f"{fee:.2f}", seq])
        seq += 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_DIR / "jobs_import.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["EventID", "JobDate", "JobName", "Client", "Fee", "Seq"])
        w.writerows(jobs)
    with open(OUTPUT_DIR / "import_log.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["EventID", "EventDate", "Title", "Result", "Reason"])
        w.writerows(log)

    skipped = sum(1 for r in log if r[3] == "Skipped")
    print(f"Events read: {len(events)} | jobs imported: {len(jobs)} | skipped: {skipped} | warnings: {len(log) - skipped}")
    print(f"Written: {OUTPUT_DIR / 'jobs_import.csv'}, {OUTPUT_DIR / 'import_log.csv'}")


if __name__ == "__main__":
    main()
