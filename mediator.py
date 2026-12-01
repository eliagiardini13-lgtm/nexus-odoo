"""Mediator: receives the offers only (never the views), and ranks every combination of one offer per department.

For each combination it simulates the line in working days (planning.py, same rules as detect.py),
discards it if a maintenance job overlaps production or a hard constraint breaks, and costs it:
department costs + lateness (per working day, by customer class) + replanning (per order that slips).
A combination that changes a department's plan for nothing (same or lower cost with that department's
baseline offer) is discarded as an unnecessary change. Ties are broken by fewer plan changes, then the
smallest maintenance shift, then earlier maintenance before later (risk grows when maintenance waits).
"""
from itertools import product

from agents.common import say
from detect import workday_numbers
from planning import as_date, covered_dates, schedule

DEPARTMENTS = ["purchasing", "production", "maintenance"]


# Takes one offer per department; returns {department: offer}.
def by_department(combo):
    return {offer["department"]: offer for offer in combo}


# Takes the purchasing offer; returns the component supply as [(date, quantity)], stock on hand first.
def supply(purchasing):
    effects = purchasing["effects"]
    return [(effects["today"], effects["on_hand"])] + [(a["date"], a["quantity"]) for a in effects["arrivals"]]


# Takes the offers of one combination; returns (slots by order, days used per line day) from the simulation.
def simulate(offers):
    p, q = offers["purchasing"], offers["production"]
    workdays = workday_numbers(q["effects"]["working_weekdays"])
    orders = q["effects"]["orders"]
    relevant = [o for o in orders if o["component"] == p["effects"]["component"]]
    slots = {s["reference"]: s for s in schedule(orders, q["effects"]["fixed"], covered_dates(relevant, supply(p)), workdays)}
    used = {}
    for ref, slot in slots.items():
        for day in slot["days"]:
            used[day] = ref
    for fixed in q["effects"]["fixed"]:
        for day in fixed["days"]:
            used[as_date(day)] = fixed["reference"]
    return slots, used


# Takes the offers of one combination and the slots/line use; returns why it is infeasible (empty if feasible).
def broken_rules(offers, slots, used):
    reasons = [f"the pieces for {ref} never arrive" for ref, s in slots.items() if not s["covered"]]
    for job in offers["maintenance"]["effects"]["jobs"]:
        clash = sorted({as_date(d) for d in job["days"]} & set(used))
        if clash:
            reasons.append(f"line overlap: {job['reference']} and {used[clash[0]]} both need {', '.join(d.isoformat() for d in clash)}")
        if job.get("latest_start") and as_date(job["days"][0]) > as_date(job["latest_start"]):
            reasons.append(f"{job['reference']} would start after its limit {job['latest_start']}")
    return reasons


# Takes the offers of one combination, the slots and the costs config; returns the cost per department.
def costs_of(offers, slots, costs):
    class_cost = costs["lateness_per_working_day_by_class"]
    orders = {o["reference"]: o for o in offers["production"]["effects"]["orders"]}
    lateness = sum((s["days_late"] or 0) * class_cost.get(orders[r]["customer_class"], 0) for r, s in slots.items())
    slipped = sum(1 for s in slots.values() if s["covered"] and s["slipped"])
    return {"purchasing": offers["purchasing"]["cost"],
            "production": offers["production"]["cost"] + slipped * costs["replanning_per_slipped_order"],
            "maintenance": offers["maintenance"]["cost"],
            "customer_lateness": lateness}


# Takes one combination and the costs config; returns its evaluation (feasibility, reasons, costs, schedule).
def evaluate(combo, costs):
    offers = by_department(combo)
    slots, used = simulate(offers)
    reasons = broken_rules(offers, slots, used)
    cost = costs_of(offers, slots, costs)
    return {"key": tuple(offers[d]["id"] for d in DEPARTMENTS), "offers": offers, "feasible": not reasons,
            "discarded_because": reasons, "costs": cost, "total": sum(cost.values()),
            "plan_changes": sum(1 for o in offers.values() if not o["baseline"]),
            "maintenance_shift": offers["maintenance"]["effects"].get("shift_working_days", 0),
            "schedule": {ref: {"days": [d.isoformat() for d in s["days"]], "ready": s["ready"].isoformat() if s["ready"] else None,
                               "days_late": s["days_late"], "slipped": s["slipped"]} for ref, s in slots.items()}}


# Takes all evaluations by key and the offers by department; returns nothing, discards unnecessary changes.
def discard_unnecessary(evaluations, offers_by_dept):
    baseline = {d: next(o for o in offers_by_dept[d] if o["baseline"]) for d in DEPARTMENTS}
    for ev in [e for e in evaluations.values() if e["feasible"]]:
        for i, dept in enumerate(DEPARTMENTS):
            if ev["offers"][dept]["baseline"]:
                continue
            other = evaluations[ev["key"][:i] + (baseline[dept]["id"],) + ev["key"][i + 1:]]
            if other["feasible"] and other["total"] <= ev["total"]:
                ev["feasible"] = False
                ev["discarded_because"] = [f"unnecessary change: same or lower cost without '{ev['offers'][dept]['description']}'"]
                break


# Takes the best and second evaluations; returns the extra unit price at which they would swap (or None).
def swap_price(best, second):
    def bought(ev):
        effects = ev["offers"]["purchasing"]["effects"]
        return (effects["quantity_bought"], effects["unit_extra"]) if effects.get("quantity_bought") else None
    b, s = bought(best), bought(second)
    if b and not s:
        qty, extra = b
        return round((second["total"] - (best["total"] - qty * extra)) / qty, 2)
    if s and not b:
        qty, extra = s
        return round((best["total"] - (second["total"] - qty * extra)) / qty, 2)
    return None


# Takes an evaluation; returns the actions it would write: the offers' actions plus the consequences
# the simulation shows (an order that slips gets a replanning note; a late customer order a new promised date).
def actions_of(ev):
    offers = ev["offers"]
    actions = offers["purchasing"]["actions"] + offers["maintenance"]["actions"] + offers["production"]["actions"]
    orders = {o["reference"]: o for o in offers["production"]["effects"]["orders"]}
    for template in offers["production"].get("action_templates", []):
        ref = template.get("production_order") or template["record"]["reference"]
        slot = ev["schedule"].get(ref)
        if not slot or not slot["days"]:
            continue
        late = slot["days_late"] or 0
        if template["kind"] == "replan" and slot["slipped"]:
            actions.append({"kind": "note", "record": template["record"], "effects": ["plan_change"] + (["customer_date_change"] if late else []),
                            "text": f"NEXUS: {ref} moves to {', '.join(say(as_date(d)) for d in slot['days'])}; "
                                    f"ready {say(as_date(slot['ready']))}" + (f", {late} working days late." if late else ".")})
        if template["kind"] == "change_promised_date" and late:
            actions.append({"kind": "change_promised_date", "record": template["record"], "production_order": ref,
                            "old_date": orders[ref]["delivery_date"], "new_date": slot["ready"], "effects": ["customer_date_change"]})
    return actions


# Takes an evaluation; returns its short neutral summary for the ranking.
def summary(ev):
    return {"offers": {d: ev["offers"][d]["id"] for d in DEPARTMENTS},
            "descriptions": {d: ev["offers"][d]["description"] for d in DEPARTMENTS},
            "costs": ev["costs"], "total": ev["total"], "schedule": ev["schedule"]}


# Takes {department: [offers]} and the costs config; returns the ranking, the best combination with its
# actions, the margin over the second, the swap price and every discarded combination with its reason.
def mediate(offers_by_dept, costs):
    combos = product(*(offers_by_dept[d] for d in DEPARTMENTS))
    evaluations = {ev["key"]: ev for ev in (evaluate(c, costs) for c in combos)}
    discard_unnecessary(evaluations, offers_by_dept)
    ranked = sorted((e for e in evaluations.values() if e["feasible"]),
                    key=lambda e: (e["total"], e["plan_changes"], abs(e["maintenance_shift"]), e["maintenance_shift"] > 0))
    discarded = [{"offers": dict(zip(DEPARTMENTS, e["key"])), "reasons": e["discarded_because"]}
                 for e in evaluations.values() if not e["feasible"]]
    if not ranked:
        return {"combinations": len(evaluations), "ranked": [], "best": None, "discarded": discarded}
    best, second = ranked[0], ranked[1] if len(ranked) > 1 else None
    return {
        "combinations": len(evaluations),
        "ranked": [summary(e) for e in ranked],
        "best": {**summary(best), "actions": actions_of(best)},
        "second": summary(second) if second else None,
        "margin": round((second["total"] - best["total"]) / best["total"], 4) if second and best["total"] else None,
        "swap_extra_unit_price": swap_price(best, second) if second else None,
        "discarded": discarded,
    }
