"""Collision detection (read-only, no decisions): one "conflict notice" from the three department views.

Usage:  python3 detect.py [revised_arrivals.json] [--line "Assembly Line 1"]

Rules, all in working days of the line (from the production view):
- components that arrive on a day can be used from the next working day;
- arrivals (plus stock on hand) go to the orders in the order of their planned start;
- the line runs one order at a time; an order is ready to deliver the working day after its last
  production day (the same convention as Odoo's plan: produced Mon-Tue, ready Wed).
"""
import argparse
import json
import pathlib
import sys
from datetime import date, timedelta

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# Takes a list of weekday names; returns the set of weekday numbers (Monday = 0).
def workday_numbers(names):
    return {WEEKDAYS.index(n) for n in names}


# Takes a date and the working weekdays; returns the first working day strictly after it.
def next_workday(day, workdays):
    day += timedelta(days=1)
    while day.weekday() not in workdays:
        day += timedelta(days=1)
    return day


# Takes a date and the working weekdays; returns it if it is a working day, else the next working day.
def on_or_after(day, workdays):
    return day if day.weekday() in workdays else next_workday(day, workdays)


# Takes a start date, a number of working days and the working weekdays; returns those working days as a list.
def working_days_from(start, count, workdays):
    days, day = [], on_or_after(start, workdays)
    while len(days) < count:
        days.append(day)
        day = next_workday(day, workdays)
    return days


# Takes two dates and the working weekdays; returns how many working days lie after a, up to and including b.
def workdays_between(a, b, workdays):
    sign, (a, b) = (1, (a, b)) if b >= a else (-1, (b, a))
    count, day = 0, a
    while day < b:
        day += timedelta(days=1)
        count += day.weekday() in workdays
    return sign * count


# Takes two lists of {quantity, date}; returns where they differ, matching quantities first-in first-out.
def arrival_changes(expected, revised, workdays):
    def units(rows):
        return sorted(([date.fromisoformat(r["date"]), r["quantity"]] for r in rows), key=lambda r: r[0])
    exp, rev, changes = units(expected), units(revised), []
    while exp and rev:
        qty = min(exp[0][1], rev[0][1])
        if exp[0][0] != rev[0][0]:
            changes.append({"quantity": qty, "expected_date": exp[0][0].isoformat(), "revised_date": rev[0][0].isoformat(),
                            "delay_working_days": workdays_between(exp[0][0], rev[0][0], workdays)})
        for rows in (exp, rev):
            rows[0][1] -= qty
            if rows[0][1] <= 0:
                rows.pop(0)
    for label, rows in (("no longer expected", exp), ("not expected by Odoo", rev)):
        changes += [{"quantity": q, "expected_date": d.isoformat() if label == "no longer expected" else None,
                     "revised_date": d.isoformat() if label != "no longer expected" else None, "note": label}
                    for d, q in rows]
    return changes


# Takes the purchasing view and the revised arrivals; returns {order reference: date its component is covered},
# None for an order the supply never covers. Orders that do not need the component are left out.
def material_dates(purchasing, revised, orders):
    needs = {d["reference"]: d["quantity_needed"] for d in purchasing["demands"]}
    supply = sorted(((date.fromisoformat(a["date"]), a["quantity"]) for a in revised["arrivals"]))
    supply.insert(0, (date.fromisoformat(purchasing["today"]), purchasing["component"]["on_hand"]))
    result, used = {}, 0.0
    for order in orders:
        if order["reference"] not in needs:
            continue
        used += needs[order["reference"]]
        total, covered = 0.0, None
        for day, qty in supply:
            total += qty
            if total >= used:
                covered = day
                break
        result[order["reference"]] = covered
    return result


# Takes the production view, the material dates and the working weekdays; returns each order's new slot.
def reschedule(production, materials, workdays):
    slots, line_free = [], None
    for order in sorted(production["orders"], key=lambda o: o["planned_start"]):
        planned = date.fromisoformat(order["planned_start"])
        start = planned
        if order["reference"] in materials:
            covered = materials[order["reference"]]
            if covered is None:
                slots.append({**order, "earliest_start": None, "new_production_days": [], "ready_date": None,
                              "days_late": None, "supply_covers_order": False})
                continue
            start = max(start, next_workday(covered, workdays))
        if line_free:
            start = max(start, line_free)
        days = working_days_from(start, round(order["working_days_on_line"]), workdays)
        ready = next_workday(days[-1], workdays)
        line_free = ready
        delivery = order["sales_order"]["delivery_date"] if order["sales_order"] else None
        late = max(0, workdays_between(date.fromisoformat(delivery), ready, workdays)) if delivery else None
        slots.append({**order, "earliest_start": days[0], "new_production_days": days, "ready_date": ready,
                      "days_late": late, "supply_covers_order": True})
    return slots


# Takes the maintenance view and the working weekdays; returns each job with the working days it blocks.
def job_days(maintenance, workdays):
    jobs = []
    for job in maintenance["jobs"]:
        start, end = date.fromisoformat(job["start"][:10]), date.fromisoformat((job["end"] or job["start"])[:10])
        days, day = [], on_or_after(start, workdays)
        while day <= end:
            days.append(day)
            day = next_workday(day, workdays)
        jobs.append({**job, "blocked_days": days})
    return jobs


# Takes the three views and the revised arrivals (all neutral dicts); returns the conflict notice.
def detect(purchasing, production, maintenance, revised):
    for name, view in (("purchasing", purchasing), ("production", production), ("maintenance", maintenance)):
        if "error" in view:
            return {"error": f"{name} view: {view['error']}"}
    if revised["purchase_order"] != purchasing["purchase_order"]["reference"]:
        return {"error": "The revised arrivals and the purchasing view are about different purchase orders."}
    weekday_names = production["line"]["working_weekdays"]
    workdays = workday_numbers(weekday_names)
    changes = arrival_changes(purchasing["expected_arrivals"], revised["arrivals"], workdays)
    materials = material_dates(purchasing, revised, production["orders"])
    needs = {d["reference"]: d["quantity_needed"] for d in purchasing["demands"]}
    slots = reschedule(production, materials, workdays)
    jobs = job_days(maintenance, workdays)
    collisions = []
    for slot in slots:
        so = slot["sales_order"] or {}
        if slot["days_late"]:
            covered = materials.get(slot["reference"])
            collisions.append({"kind": "late_delivery", "between": ["purchasing", "production"],
                               "production_order": slot["reference"], "sales_order": so.get("reference"),
                               "customer": so.get("customer"), "customer_class": so.get("customer_class"),
                               "delivery_date": so.get("delivery_date"), "ready_date": slot["ready_date"].isoformat(),
                               "days_late": slot["days_late"], "component": purchasing["purchase_order"]["component"],
                               "quantity_needed": needs.get(slot["reference"]),
                               "pieces_covered_on": covered.isoformat() if covered else None,
                               "line_working_weekdays": weekday_names})
        for job in jobs:
            overlap = sorted(set(slot["new_production_days"]) & set(job["blocked_days"]))
            if overlap:
                collisions.append({"kind": "line_overlap", "between": ["production", "maintenance"],
                                   "line": production["line"]["name"], "production_order": slot["reference"],
                                   "maintenance_job": job["reference"], "days": [d.isoformat() for d in overlap],
                                   "line_working_weekdays": weekday_names})
    involved = {dept for c in collisions for dept in c["between"]} | ({"purchasing"} if changes else set())
    warnings = list(dict.fromkeys(purchasing.get("warnings", []) + production.get("warnings", [])
                                  + [f"Production order {s['reference']} is not covered by the revised arrivals."
                                     for s in slots if not s["supply_covers_order"]]))
    return {
        "conflict": bool(collisions),
        "departments_involved": sorted(involved),
        "line": production["line"]["name"],
        "line_working_weekdays": weekday_names,
        "purchase_order": purchasing["purchase_order"]["reference"],
        "component": purchasing["purchase_order"]["component"],
        "arrival_changes": changes,
        "collisions": collisions,
        "production_orders": [{
            "reference": s["reference"], "product": s["product"], "quantity": s["quantity"],
            "planned_start": s["planned_start"], "planned_end": s["planned_end"],
            "earliest_start": s["earliest_start"].isoformat() if s["earliest_start"] else None,
            "new_production_days": [d.isoformat() for d in s["new_production_days"]],
            "ready_date": s["ready_date"].isoformat() if s["ready_date"] else None,
            "delivery_date": s["sales_order"]["delivery_date"] if s["sales_order"] else None,
            "days_late": s["days_late"]} for s in slots],
        "maintenance_jobs": [{"reference": j["reference"], "title": j["title"],
                              "blocked_days": [d.isoformat() for d in j["blocked_days"]]} for j in jobs],
        "warnings": warnings,
        "today": purchasing["today"],
    }


# Takes the revised arrivals and a line name; returns the three department views (each with its own key).
def gather(revised, line):
    from views._base import safely
    from views.maintenance import maintenance_view
    from views.production import production_view
    from views.purchasing import purchasing_view
    return (safely(purchasing_view, revised["purchase_order"], revised.get("component")),
            safely(production_view, line), safely(maintenance_view, line))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("arrivals", nargs="?", default=str(pathlib.Path(__file__).parent / "revised_arrivals.json"))
    parser.add_argument("--line", default="Assembly Line 1")
    args = parser.parse_args()
    try:
        revised = json.loads(pathlib.Path(args.arrivals).read_text())
    except (OSError, ValueError) as error:
        print(json.dumps({"error": f"Cannot read revised arrivals: {error}"}))
        sys.exit(0)
    print(json.dumps(detect(*gather(revised, args.line), revised), indent=2, ensure_ascii=False))
