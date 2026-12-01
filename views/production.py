"""Production view (read-only, production key only): the open orders on one production line.

Usage:  python3 views/production.py ["Assembly Line 1"]
"""
import pathlib
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from views._base import department_env, line_config, safely, show  # noqa: E402
from show_scenario import get, rows  # noqa: E402
from impact import OPEN_MOVE, local_date, num, sales_order  # noqa: E402

MODELS = ["res.users", "mrp.workcenter", "mrp.workorder", "mrp.production", "stock.move", "resource.calendar",
          "resource.calendar.attendance", "stock.reference", "sale.order", "sale.order.line", "res.partner",
          "res.partner.category", "product.product"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# Takes env and a calendar id; returns (working weekday names, hours per working day).
def calendar(env, calendar_id):
    cal = get(env, "resource.calendar", "read", ids=[calendar_id], fields=["hours_per_day", "attendance_ids"])[0]
    slots = get(env, "resource.calendar.attendance", "read", ids=cal["attendance_ids"], fields=["dayofweek", "day_period"])
    days = sorted({int(s["dayofweek"]) for s in slots if s["day_period"] != "lunch"})
    return [WEEKDAYS[d] for d in days], cal["hours_per_day"]


# Takes env and an MO id; returns the components it still waits for (not reserved), with quantities.
def waiting_for(env, production_id):
    moves = rows(env, "stock.move", [("raw_material_production_id", "=", production_id), OPEN_MOVE,
                                     ("state", "!=", "assigned")], ["product_id", "product_qty"])
    return [{"component": m["product_id"][1], "quantity": num(m["product_qty"])} for m in moves]


# Takes a line name; returns the production view as a dict: the line and its open orders, earliest first.
def production_view(line_name):
    env = department_env("production", MODELS)
    tz = ZoneInfo(get(env, "res.users", "context_get").get("tz") or "UTC")
    lines = rows(env, "mrp.workcenter", [("name", "=", line_name)], ["name", "resource_calendar_id"])
    if not lines:
        return {"error": f"No production line named {line_name!r}."}
    weekdays, hours_per_day = calendar(env, lines[0]["resource_calendar_id"][0])
    minutes = {}
    for wo in rows(env, "mrp.workorder", [("workcenter_id", "=", lines[0]["id"]), ("state", "not in", ["done", "cancel"])],
                   ["production_id", "duration_expected"]):
        minutes[wo["production_id"][0]] = minutes.get(wo["production_id"][0], 0.0) + wo["duration_expected"]
    productions = get(env, "mrp.production", "read", ids=sorted(minutes),
                      fields=["name", "product_id", "product_qty", "state", "date_start", "date_finished",
                              "reference_ids", "sale_line_id"])
    orders, warnings = [], []
    for mo in sorted(productions, key=lambda p: p["date_start"] or ""):
        so = sales_order(env, mo, tz)
        orders.append({
            "reference": mo["name"], "product": mo["product_id"][1], "quantity": num(mo["product_qty"]),
            "status": mo["state"], "planned_start": local_date(mo["date_start"], tz),
            "planned_end": local_date(mo["date_finished"], tz),
            "working_days_on_line": num(minutes[mo["id"]] / 60 / hours_per_day),
            "waiting_for": waiting_for(env, mo["id"]),
            "sales_order": so,
        })
        if not so:  # an order for stock: does the finished product's stock cover its demand?
            stock = get(env, "product.product", "read", ids=[mo["product_id"][0]], fields=["qty_available", "outgoing_qty"])[0]
            orders[-1]["stock_cover"] = {"on_hand": num(stock["qty_available"]), "required": num(stock["outgoing_qty"])}
        if not so:
            warnings.append(f"Production order {mo['name']} has no linked sales order.")
        elif not so["customer_class"]:
            warnings.append(f"Customer {so['customer']} (sales order {so['reference']}) has no class.")
    return {"line": {"name": lines[0]["name"], "working_weekdays": weekdays, "hours_per_day": num(hours_per_day),
                     "one_order_at_a_time": True},
            "orders": orders, "warnings": warnings, "today": datetime.now(tz).date().isoformat()}


if __name__ == "__main__":
    show(safely(production_view, sys.argv[1] if len(sys.argv) > 1 else next(iter(line_config()))))
