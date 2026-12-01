"""Purchasing agent: offers from the purchasing view, the revised arrivals and its own collision entries only.

Vendor lead time is counted in CALENDAR days, then moved to the next working day if it lands on a
weekend. Reason: Odoo's vendor lead time (the "delay" on a vendor price) is in calendar days, and Odoo
itself dates an RFQ as order date + delay; counting working days would promise a later date than the
vendor's own figure. Receipts only happen on working days, hence the move to the next working day.
"""
from datetime import date, timedelta

from agents.common import record, say, weekdays_from
from detect import on_or_after
from planning import as_date


# Takes the PO reference and the revised arrivals; returns the note asking purchasing to update the PO by hand.
def arrivals_note(po, revised):
    lines = ", ".join(f"{a['quantity']} pcs on {say(as_date(a['date']))}" for a in revised["arrivals"])
    return {"kind": "note", "record": record("purchase_order", po),
            "text": f"NEXUS: please update the expected arrivals of {po} by hand: {lines}. "
                    f"Odoo keeps one expected date per order line, so this cannot be split over the API.",
            "effects": []}


# Takes the view and the late-delivery entries; returns the quantity that arrives too late for some order.
def missing_quantity(collisions):
    return sum(c.get("quantity_needed") or 0 for c in collisions if c["kind"] == "late_delivery")


# Takes the view, revised arrivals and collision entries naming purchasing; returns the list of offers.
def offers(view, revised, collisions):
    po, component = view["purchase_order"]["reference"], view["purchase_order"]["component"]
    today, workdays = as_date(view["today"]), weekdays_from(collisions)
    base = {"component": component, "on_hand": view["component"]["on_hand"], "today": view["today"],
            "arrivals": revised["arrivals"]}
    note = arrivals_note(po, revised)
    result = [{"id": "purchasing-wait", "department": "purchasing", "baseline": True,
               "description": f"Wait: the supplier's revised dates for {po} stand",
               "actions": [note], "effects": {**base, "spend": 0}, "cost": 0, "hard_constraints": []}]
    missing = missing_quantity(collisions)
    for n, alt in enumerate(view["alternative_sources"] if missing else [], start=1):
        arrival = on_or_after(today + timedelta(days=alt["lead_time_days"]), workdays)
        cost = alt["extra_unit_price"] * missing
        rfq = {"kind": "create_draft_rfq", "record": record("purchase_order", None, vendor=alt["vendor"]),
               "vendor": alt["vendor"], "component": component, "quantity": missing,
               "unit_price": alt["unit_price"], "expected_date": arrival.isoformat(),
               "effects": ["plan_change", "spend"], "spend": cost}
        result.append({"id": f"purchasing-buy-{n}", "department": "purchasing", "baseline": False,
                       "description": f"Buy {missing} {component} from {alt['vendor']} "
                                      f"(+{alt['extra_unit_price']} per unit, arrives {say(arrival)})",
                       "actions": [rfq, note],
                       "effects": {**base, "spend": cost, "unit_extra": alt["extra_unit_price"], "quantity_bought": missing,
                                   "arrivals": revised["arrivals"] + [{"quantity": missing, "date": arrival.isoformat()}]},
                       "cost": cost,
                       "hard_constraints": [{"rule": "draft_only", "detail": "the RFQ is created as a draft, never confirmed"}]})
    return result
