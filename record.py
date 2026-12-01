"""Decision record: decisions/record.jsonl, append-only. One JSON line per event, each with decision id and time.

Events: notice, offers, combinations, choice, fence, note_written, approval, write, verification, status.
"""
import json
import pathlib
from datetime import datetime, timezone

PATH = pathlib.Path(__file__).parent / "decisions" / "record.jsonl"


# Takes nothing; returns a new decision id based on the current UTC time, e.g. "D-20261112-181502-123".
def new_id():
    now = datetime.now(timezone.utc)
    return f"D-{now:%Y%m%d-%H%M%S}-{now.microsecond // 1000:03d}"


# Takes a decision id, an event name, its data and the record path; returns the entry it appended.
def append(decision_id, event, data, path=PATH):
    entry = {"decision_id": decision_id, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "event": event, "data": data}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as file:  # append only: never rewritten
        file.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    return entry


# Takes the record path and an optional decision id; returns the entries in order (all, or that decision's).
def entries(path=PATH, decision_id=None):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if decision_id is None or r["decision_id"] == decision_id]
