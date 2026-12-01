"""In-memory views shaped like the seeded scenario (run Thu 12 Nov 2026, D0 = Mon 16 Nov 2026). No Odoo."""
import copy
from datetime import date, timedelta

D0 = date(2026, 11, 16)
TODAY = "2026-11-12"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
TITLE = "Preventive maintenance – Assembly Line 1 main drive"


# Takes an offset from D0; returns that date as an ISO string.
def day(offset):
    return (D0 + timedelta(days=offset)).isoformat()


# Takes a reference, product, quantity, start/end offsets, needed pieces and sales order; returns a production order.
def order(ref, product, qty, start, end, needed, so):
    return {"reference": ref, "product": product, "quantity": qty, "status": "confirmed",
            "planned_start": day(start), "planned_end": day(end), "working_days_on_line": 2,
            "waiting_for": [{"component": "CB-100", "quantity": needed}] if needed else [], "sales_order": so}


# Takes the alternative vendor's extra unit price; returns (purchasing, production, maintenance views, revised).
def scenario(extra=12):
    so_a = {"reference": "S00037", "customer": "Alfa Automation", "customer_class": "Class A", "delivery_date": day(9)}
    so_b = {"reference": "S00038", "customer": "Beta Industrie", "customer_class": "Class C", "delivery_date": day(11)}
    purchasing = {
        "purchase_order": {"reference": "P00018", "status": "confirmed", "vendor": "Circuitech Components",
                           "component": "CB-100", "unit": "Units", "quantity": 100, "quantity_received": 0,
                           "unit_price": 30, "planned_receipt": day(2), "notes": []},
        "expected_arrivals": [{"quantity": 100, "date": day(2)}],
        "component": {"on_hand": 0, "incoming": 100, "required": 100},
        "demands": [{"reference": "WH/MO/00019", "quantity_needed": 60, "sales_order": so_a},
                    {"reference": "WH/MO/00020", "quantity_needed": 40, "sales_order": so_b}],
        "alternative_sources": [{"vendor": "Rapid PCB Supply", "unit_price": 30 + extra, "extra_unit_price": extra,
                                 "lead_time_days": 6, "minimum_quantity": 0}],
        "currency": "USD", "today": TODAY, "warnings": []}
    production = {"line": {"name": "Assembly Line 1", "working_weekdays": WEEKDAYS, "hours_per_day": 8,
                           "one_order_at_a_time": True},
                  "orders": [order("WH/MO/00019", "Module A", 60, 7, 9, 60, so_a),
                             order("WH/MO/00020", "Module B", 40, 9, 11, 40, so_b)],
                  "warnings": [], "today": TODAY}
    maintenance = {"line": "Assembly Line 1", "equipment": ["Assembly Line 1 main drive"],
                   "jobs": [{"reference": "MR-8", "title": TITLE, "equipment": "Assembly Line 1 main drive",
                             "kind": "preventive", "stage": "New Request", "start": f"{day(21)} 09:00",
                             "end": f"{day(22)} 17:00", "duration_hours": 32.0, "notes": []}],
                   "today": TODAY}
    revised = {"purchase_order": "P00018", "component": "CB-100",
               "arrivals": [{"quantity": 60, "date": day(4)}, {"quantity": 40, "date": day(18)}]}
    return purchasing, production, maintenance, revised


# Takes the views; returns deep copies, so a test can change them freely.
def fresh(*views):
    return copy.deepcopy(views)
