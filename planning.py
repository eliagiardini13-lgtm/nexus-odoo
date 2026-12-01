"""Line simulation in working days, shared by the production agent and the mediator (no Odoo, no decisions).

Same rules as detect.py: pieces can be used from the working day after they arrive; supply goes to the
orders in sequence order; the line runs one order at a time, in sequence order; an order is ready the
working day after its last production day. Orders that are not part of the sequence stay on their
planned days ("fixed") and the sequence works around them.
"""
from datetime import date

from detect import next_workday, on_or_after, working_days_from, workdays_between


# Takes a date or ISO string; returns a date.
def as_date(value):
    return value if isinstance(value, date) else date.fromisoformat(value[:10])


# Takes the orders in sequence order and the supply as [(date, quantity)]; returns {order: date its pieces
# are covered, or None if never}. Orders that need nothing scarce are left out (no material limit).
def covered_dates(orders, supply):
    supply = sorted((as_date(d), q) for d, q in supply)
    result, used = {}, 0.0
    for order in orders:
        if not order.get("quantity_needed"):
            continue
        used += order["quantity_needed"]
        total = 0.0
        result[order["reference"]] = None
        for day, qty in supply:
            total += qty
            if total >= used:
                result[order["reference"]] = day
                break
    return result


# Takes the fixed orders and the working weekdays; returns the set of line days they occupy.
def fixed_days(fixed):
    return {as_date(d) for order in fixed for d in order["days"]}


# Takes the sequence orders, fixed orders, {order: covered date} and working weekdays;
# returns one slot per order: new days, ready date, days late, slipped, covered.
def schedule(orders, fixed, covered, workdays):
    busy, line_free, slots = fixed_days(fixed), None, []
    for order in orders:
        planned = as_date(order["planned_start"])
        if order["reference"] in covered and covered[order["reference"]] is None:
            slots.append({"reference": order["reference"], "covered": False, "days": [], "ready": None,
                          "days_late": None, "slipped": True})
            continue
        start = planned
        if covered.get(order["reference"]):
            start = max(start, next_workday(covered[order["reference"]], workdays))
        if line_free:
            start = max(start, line_free)
        start = on_or_after(start, workdays)
        days = working_days_from(start, order["working_days"], workdays)
        while busy & set(days):  # skip days taken by fixed orders
            start = next_workday(start, workdays)
            days = working_days_from(start, order["working_days"], workdays)
        busy |= set(days)
        ready = next_workday(days[-1], workdays)
        line_free = ready
        delivery = order.get("delivery_date")
        late = max(0, workdays_between(as_date(delivery), ready, workdays)) if delivery else 0
        slots.append({"reference": order["reference"], "covered": True, "days": days, "ready": ready,
                      "days_late": late, "slipped": days[0] > planned})
    return slots
