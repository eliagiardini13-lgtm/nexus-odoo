"""Production agent: offers from the production view and its own collision entries only.

Each offer is one order sequence on the line. Rules:
- never a lower customer class before a higher one when both need the same scarce pieces
  (class rank = lateness cost per day in config/costs.json, higher cost = higher class);
- a customer with no class: an alert, and no offer for that order (it stays on its planned days);
- an order for stock: after the customer orders if the finished product's stock covers its demand,
  otherwise flagged with an alert.
"""
from itertools import permutations

from agents.common import record, weekdays_from
from detect import working_days_from
from planning import as_date, schedule


# Takes a production order from the view; returns its scarce component and quantity (or (None, 0)).
def needs(order):
    waiting = order["waiting_for"]
    return (waiting[0]["component"], waiting[0]["quantity"]) if waiting else (None, 0)


# Takes an order and the class costs; returns (kind, rank, alert): kind is "customer", "stock" or "no_class".
def classify(order, class_costs):
    so = order["sales_order"]
    if not so:
        cover = order.get("stock_cover") or {}
        ok = cover and cover["on_hand"] >= cover["required"]
        alert = None if ok else f"Order for stock {order['reference']}: the finished product's stock does not cover its demand."
        return ("stock" if ok else "stock_uncovered"), -1, alert
    if not so["customer_class"]:
        return "no_class", None, (f"Customer {so['customer']} (sales order {so['reference']}) has no class: "
                                  f"no proposal for {order['reference']}.")
    if so["customer_class"] not in class_costs:
        return "customer", 0, f"Class {so['customer_class']} of {so['customer']} has no lateness cost in config/costs.json."
    return "customer", class_costs[so["customer_class"]], None


# Takes a sequence of (order, kind, rank); returns True if it respects the class and stock rules.
def allowed(sequence):
    for i, (a, kind_a, rank_a) in enumerate(sequence):
        for b, kind_b, rank_b in sequence[i + 1:]:
            same_pieces = needs(a)[0] and needs(a)[0] == needs(b)[0]
            if same_pieces and kind_a == kind_b == "customer" and rank_a < rank_b:
                return False  # lower class served before a higher class
            if kind_a == "stock" and kind_b == "customer":
                return False  # covered stock orders come after customer orders
    return True


# Takes an order from the view and the line weekdays; returns the neutral order facts the mediator needs.
def order_facts(order):
    component, quantity = needs(order)
    so = order["sales_order"] or {}
    return {"reference": order["reference"], "product": order["product"], "quantity": order["quantity"],
            "component": component, "quantity_needed": quantity, "planned_start": order["planned_start"],
            "working_days": round(order["working_days_on_line"]), "delivery_date": so.get("delivery_date"),
            "sales_order": so.get("reference"), "customer": so.get("customer"), "customer_class": so.get("customer_class")}


# Takes an order and the line weekdays; returns it as a fixed order on its planned days.
def fixed_order(order, workdays):
    days = working_days_from(as_date(order["planned_start"]), round(order["working_days_on_line"]), workdays)
    return {"reference": order["reference"], "days": [d.isoformat() for d in days]}


# Takes the sequence facts, fixed orders, the late-delivery entries and weekdays; returns lateness per scenario
# the agent knows: "as_planned" (pieces on time) and "revised" (pieces covered as the conflict notice says).
def lateness(facts, fixed, collisions, workdays):
    revised = {c["production_order"]: as_date(c["pieces_covered_on"]) if c.get("pieces_covered_on") else None
               for c in collisions if c["kind"] == "late_delivery"}
    return {name: {s["reference"]: s["days_late"] for s in schedule(facts, fixed, covered, workdays)}
            for name, covered in (("as_planned", {}), ("revised", revised))}


# Takes the view, collision entries naming production and the costs config; returns the list of offers.
def offers(view, collisions, costs):
    workdays = weekdays_from(collisions) if collisions else {0, 1, 2, 3, 4}
    class_costs = costs["lateness_per_working_day_by_class"]
    scarce = {c.get("component") for c in collisions if c.get("component")}
    alerts, movable, fixed = [], [], []
    for order in view["orders"]:
        kind, rank, alert = classify(order, class_costs)
        if alert:
            alerts.append({"kind": "alert", "record": record("production_order", order["reference"]),
                           "text": f"NEXUS: {alert}", "effects": []})
        if kind != "no_class" and needs(order)[0] in scarce:
            movable.append((order, kind, rank))
        else:
            fixed.append(fixed_order(order, workdays))
    planned = sorted(movable, key=lambda item: item[0]["planned_start"])
    result = []
    for n, sequence in enumerate((s for s in permutations(planned) if allowed(list(s))), start=1):
        facts = [order_facts(o) for o, _, _ in sequence]
        refs = [f["reference"] for f in facts]
        templates = [{"kind": "replan", "record": record("production_order", f["reference"]), "when": "slips"} for f in facts]
        templates += [{"kind": "change_promised_date", "record": record("sales_order", f["sales_order"]),
                       "production_order": f["reference"], "when": "late"} for f in facts if f["sales_order"]]
        result.append({
            "id": f"production-seq-{n}", "department": "production",
            "baseline": refs == [o["reference"] for o, _, _ in planned],
            "description": f"{view['line']['name']}: " + " then ".join(refs),
            "actions": list(alerts), "action_templates": templates,
            "effects": {"line": view["line"]["name"], "working_weekdays": view["line"]["working_weekdays"],
                        "sequence": refs, "orders": facts, "fixed": fixed},
            "lateness_by_scenario": lateness(facts, fixed, collisions, workdays),
            "cost": 0,
            "hard_constraints": [{"rule": "class_priority",
                                  "detail": "no lower class before a higher class on the same scarce pieces"}],
            "alerts": [a["text"] for a in alerts]})
    if not result:  # nothing to sequence: one offer that keeps the plan, with the alerts
        result.append({"id": "production-keep", "department": "production", "baseline": True,
                       "description": f"{view['line']['name']}: keep the plan", "actions": list(alerts),
                       "action_templates": [], "effects": {"line": view["line"]["name"],
                       "working_weekdays": view["line"]["working_weekdays"], "sequence": [], "orders": [], "fixed": fixed},
                       "lateness_by_scenario": {}, "cost": 0, "hard_constraints": [], "alerts": [a["text"] for a in alerts]})
    return result
