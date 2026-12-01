"""Small helpers shared by the department agents (no Odoo, neutral names only)."""
from detect import workday_numbers

DEFAULT_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


# Takes the collision entries an agent received; returns the line's working weekday numbers
# (Monday-Friday when no entry carries them).
def weekdays_from(collisions):
    names = next((c["line_working_weekdays"] for c in collisions if c.get("line_working_weekdays")), DEFAULT_WEEKDAYS)
    return workday_numbers(names)


# Takes a record type and reference (and optional extra fields); returns a neutral record pointer.
def record(kind, reference, **extra):
    return {"type": kind, "reference": reference, **extra}


# Takes a date; returns it written for people, e.g. "Fri 04 Dec".
def say(day):
    return f"{day:%a %d %b}"
