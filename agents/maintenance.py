"""Maintenance agent: offers from the maintenance view and its own collision entries only.

For a job named in a collision: keep the planned days; every earlier slot of the same length (from the
next working day on, if the job's constraints allow moving earlier); every later slot within the
job's stated limit. Beyond the limit is never offered. The agent cannot see the line's plan, so
"free" is a hard constraint the mediator checks. Constraints come from config/maintenance_constraints.json,
matched by job title.
"""
from agents.common import record, say, weekdays_from
from detect import job_days, next_workday, workdays_between, working_days_from
from planning import as_date


# Takes a start date and a number of working days; returns the date that many working days later.
def add_workdays(day, count, workdays):
    for _ in range(count):
        day = next_workday(day, workdays)
    return day


# Takes a job title and the constraints config; returns that job's constraints (or None).
def constraints_for(title, constraints):
    return next((c for c in constraints["jobs"] if c["match_title"] == title), None)


# Takes a job, its new days, the planned days, the limit, weekdays, cost, a number and the other jobs'
# (unchanged) effects; returns one move offer.
def move_offer(job, days, planned, latest_start, workdays, cost, n, others):
    shift = workdays_between(planned[0], days[0], workdays)
    direction = "earlier" if shift < 0 else "later"
    start_time, end_time = job["start"][11:], (job["end"] or job["start"])[11:]
    action = {"kind": "move_maintenance", "record": record("maintenance_job", job["reference"], title=job["title"]),
              "direction": direction, "new_start": f"{days[0]} {start_time}", "new_end": f"{days[-1]} {end_time}",
              "planned_start": planned[0].isoformat(), "latest_start": latest_start.isoformat(),
              "effects": ["plan_change"]}
    return {"id": f"maintenance-{direction}-{n}", "department": "maintenance", "baseline": False,
            "description": f"Move {job['reference']} {direction} to {say(days[0])}-{say(days[-1])}",
            "actions": [action],
            "effects": {"jobs": [{"reference": job["reference"], "days": [d.isoformat() for d in days],
                                  "planned_days": [d.isoformat() for d in planned], "latest_start": latest_start.isoformat()}]
                                + others,
                        "shift_working_days": shift},
            "cost": cost,
            "hard_constraints": [{"rule": "line_must_be_free", "days": [d.isoformat() for d in days]},
                                 {"rule": "not_after", "latest_start": latest_start.isoformat()}]}


# Takes the view, collision entries naming maintenance, the constraints and costs configs; returns the offers.
def offers(view, collisions, constraints, costs):
    workdays = weekdays_from(collisions)
    jobs = job_days(view, workdays)
    keep_effects = [{"reference": j["reference"], "days": [d.isoformat() for d in j["blocked_days"]],
                     "planned_days": [d.isoformat() for d in j["blocked_days"]], "latest_start": None} for j in jobs]
    result = [{"id": "maintenance-keep", "department": "maintenance", "baseline": True,
               "description": "Keep the planned maintenance days", "actions": [],
               "effects": {"jobs": keep_effects, "shift_working_days": 0}, "cost": 0, "hard_constraints": []}]
    named = {c["maintenance_job"] for c in collisions if c.get("maintenance_job")}
    for job in (j for j in jobs if j["reference"] in named):
        rules, planned = constraints_for(job["title"], constraints), job["blocked_days"]
        if not rules or not planned:
            continue
        latest = add_workdays(planned[0], rules["max_slip_working_days"], workdays)
        result[0]["effects"]["jobs"] = [{**e, "latest_start": latest.isoformat()} if e["reference"] == job["reference"] else e
                                        for e in result[0]["effects"]["jobs"]]
        starts = []
        if rules["may_move_earlier_if_line_free"]:
            day = next_workday(as_date(view["today"]), workdays)
            while day < planned[0]:
                starts.append((day, costs["maintenance_earlier_if_line_free"]))
                day = next_workday(day, workdays)
        day = next_workday(planned[0], workdays)
        while day <= latest:
            starts.append((day, costs["maintenance_later_within_limit"]))
            day = next_workday(day, workdays)
        others = [e for e in keep_effects if e["reference"] != job["reference"]]
        for n, (start, cost) in enumerate(starts, start=1):
            result.append(move_offer(job, working_days_from(start, len(planned), workdays), planned, latest,
                                     workdays, cost, n, others))
    return result
