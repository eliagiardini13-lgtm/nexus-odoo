"""Maintenance view (read-only, maintenance key only): the open maintenance jobs on one production line.

Usage:  python3 views/maintenance.py ["Assembly Line 1"]
The line's equipment comes from line_equipment.json (Odoo Community has no native equipment-to-line link).
"""
import pathlib
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from views._base import department_env, line_config, safely, show  # noqa: E402
from show_scenario import get, rows, text_of  # noqa: E402

MODELS = ["res.users", "maintenance.request", "maintenance.equipment", "mail.message"]


# Takes an Odoo UTC datetime string (or False) and a time zone; returns local "YYYY-MM-DD HH:MM", or None.
def local_time(value, tz):
    if not value:
        return None
    utc = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return utc.astimezone(tz).strftime("%Y-%m-%d %H:%M")


# Takes env, a job id and the time zone; returns the job's notes as raw text, not interpreted.
def job_notes(env, job_id, tz):
    messages = rows(env, "mail.message", [("model", "=", "maintenance.request"), ("res_id", "=", job_id),
                                          ("message_type", "=", "comment")], ["date", "author_id", "body"], order="date asc")
    return [{"date": local_time(m["date"], tz), "author": m["author_id"][1] if m["author_id"] else None,
             "text": text_of(m["body"])} for m in messages]


# Takes a line name; returns the maintenance view as a dict: the line's equipment and its open jobs.
def maintenance_view(line_name):
    links = line_config()
    if line_name not in links:
        return {"error": f"No equipment linked to {line_name!r} in line_equipment.json."}
    env = department_env("maintenance", MODELS)
    tz = ZoneInfo(get(env, "res.users", "context_get").get("tz") or "UTC")
    equipment = rows(env, "maintenance.equipment", [("name", "in", links[line_name]["equipment"])], ["name"])
    jobs = rows(env, "maintenance.request", [("equipment_id", "in", [e["id"] for e in equipment]), ("done", "=", False)],
                ["name", "equipment_id", "maintenance_type", "schedule_date", "schedule_end", "duration", "stage_id"],
                order="schedule_date asc")
    return {
        "line": line_name,
        "equipment": [e["name"] for e in equipment],
        "jobs": [{"reference": f"MR-{job['id']}", "title": job["name"], "equipment": job["equipment_id"][1],
                  "kind": job["maintenance_type"], "stage": job["stage_id"][1] if job["stage_id"] else None,
                  "start": local_time(job["schedule_date"], tz), "end": local_time(job["schedule_end"], tz),
                  "duration_hours": job["duration"], "notes": job_notes(env, job["id"], tz)} for job in jobs],
        "today": datetime.now(tz).date().isoformat(),
    }


if __name__ == "__main__":
    show(safely(maintenance_view, sys.argv[1] if len(sys.argv) > 1 else next(iter(line_config()))))
