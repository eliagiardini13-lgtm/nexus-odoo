"""Read-only: describe what a purchase order's component feeds, as neutral JSON.

Usage:  python3 impact.py P00015 [component]
The optional component (e.g. "CB-100" or "FURN_0269") is needed only when the purchase order
has several products. All reads go through the read-only guard of show_scenario.py.
"""
import json
import re
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from client import load_env
from show_scenario import get, rows, text_of

OPEN_MOVE = ("state", "not in", ["done", "cancel"])
CLASS_TAG = re.compile(r"^class\s+\S+", re.IGNORECASE)  # customer class tags look like "Class A"
PO_STATUS = {"draft": "draft", "sent": "sent", "to approve": "awaiting approval",
             "purchase": "confirmed", "done": "locked", "cancel": "cancelled"}


# Takes an Odoo UTC datetime string (or False) and a time zone; returns the local date "YYYY-MM-DD", or None.
def local_date(value, tz):
    if not value:
        return None
    utc = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return utc.astimezone(tz).date().isoformat()


# Takes a number; returns it as an int when whole, else rounded to 2 decimals (for clean JSON).
def num(value):
    return int(value) if float(value).is_integer() else round(value, 2)


# Takes env; returns (time zone, company currency id, currency code, {currency id: rate}).
def setup(env):
    context = get(env, "res.users", "context_get")
    user = get(env, "res.users", "read", ids=[context["uid"]], fields=["company_id"])[0]
    company = get(env, "res.company", "read", ids=[user["company_id"][0]], fields=["currency_id"])[0]
    rates = {c["id"]: c["rate"] or 1.0 for c in rows(env, "res.currency", [("active", "in", [True, False])],
                                                     ["rate"])}
    return ZoneInfo(context.get("tz") or "UTC"), company["currency_id"][0], company["currency_id"][1], rates


# Takes an amount, its currency id, the company currency id and the rates; returns it in the company currency.
def convert(amount, currency, company_currency, rates):
    return amount if currency == company_currency else amount * rates[company_currency] / rates[currency]


# Takes env and a unit-of-measure id; returns how many reference units it holds (e.g. Dozens -> 12).
def uom_factor(env, uom_id):
    return get(env, "uom.uom", "read", ids=[uom_id], fields=["factor"])[0]["factor"] or 1.0


# Takes env, a PO reference and an optional component filter; returns (PO dict, its lines for one product) or an error dict.
def purchase_lines(env, reference, component):
    found = rows(env, "purchase.order", [("name", "=", reference)],
                 ["name", "partner_id", "currency_id", "state", "order_line"])
    if not found:
        return {"error": f"No purchase order with reference {reference!r}."}
    po = found[0]
    lines = [l for l in get(env, "purchase.order.line", "read", ids=po["order_line"],
                            fields=["product_id", "product_qty", "product_uom_qty", "qty_received", "price_unit",
                                    "date_planned", "move_ids"])
             if l["product_id"]]
    products = {l["product_id"][0]: l["product_id"][1] for l in lines}
    if component:
        products = {pid: name for pid, name in products.items() if component.lower() in name.lower()}
    if len(products) != 1:
        what = "no matching product" if not products else "several products"
        return {"error": f"{reference} has {what}; pass one of them as the component.",
                "components": sorted({l["product_id"][1] for l in lines})}
    product = next(iter(products))
    return po, [l for l in lines if l["product_id"][0] == product]


# Takes env, the PO lines of the component and the time zone; returns one {quantity, date} per receipt Odoo expects.
def expected_arrivals(env, lines, tz):
    move_ids = [m for line in lines for m in line["move_ids"]]
    moves = get(env, "stock.move", "read", ids=move_ids, fields=["product_qty", "date", "picking_id", "state"])
    by_receipt = {}
    for move in moves:
        if move["state"] in ("done", "cancel"):
            continue
        key = (move["picking_id"][0] if move["picking_id"] else None, local_date(move["date"], tz))
        by_receipt[key] = by_receipt.get(key, 0.0) + move["product_qty"]
    return [{"quantity": num(qty), "date": when} for (_, when), qty in sorted(by_receipt.items(), key=lambda kv: kv[0][1] or "")]


# Takes env, an MO id and the component id; returns True if every other component of the MO is reserved
# or forecast to be available in full (True when the MO needs nothing else).
def other_components_available(env, production_id, product_id):
    moves = rows(env, "stock.move", [("raw_material_production_id", "=", production_id), ("product_id", "!=", product_id),
                                     OPEN_MOVE], ["state", "product_qty", "forecast_availability"])
    return all(m["state"] == "assigned" or m["forecast_availability"] >= m["product_qty"] for m in moves)


# Takes the impact dict (neutral names only); returns plain-English warnings about gaps in the data.
def warnings(impact):
    po, component, demands = impact["purchase_order"], impact["component"], impact["demands"]
    found = []
    total = num(sum(d["quantity_needed"] for d in demands))
    if component["required"] != total:
        found.append(f"{po['component']}: {component['required']} {po['unit']} are required in total, but the "
                     f"manufacturing orders listed need {total}. The difference is other demand, such as deliveries.")
    for d in demands:
        if not d["sales_order"]:
            found.append(f"Manufacturing order {d['reference']} has no linked sales order, so no customer or delivery date is known.")
        elif not d["sales_order"]["customer_class"]:
            found.append(f"Customer {d['sales_order']['customer']} (sales order {d['sales_order']['reference']}) has no class.")
    if po["status"] == "confirmed" and not impact["expected_arrivals"] and po["quantity_received"] < po["quantity"]:
        found.append(f"Purchase order {po['reference']} is confirmed but Odoo expects no receipt for it, "
                     f"so its quantity is not counted as incoming.")
    for alt in impact["alternative_sources"]:
        if po["unit_price"] and alt["unit_price"] > 2 * po["unit_price"]:
            found.append(f"Alternative vendor {alt['vendor']} charges {alt['unit_price']} per {po['unit']}, "
                         f"more than double the current {po['unit_price']}.")
    return found


# Takes env, the PO id and the time zone; returns its chatter notes as raw text with date and author.
def notes(env, po_id, tz):
    messages = rows(env, "mail.message", [("model", "=", "purchase.order"), ("res_id", "=", po_id),
                                          ("message_type", "=", "comment")],
                    ["date", "author_id", "body"], order="date asc")
    return [{"date": local_date(m["date"], tz), "author": m["author_id"][1] if m["author_id"] else None,
             "text": text_of(m["body"])} for m in messages]


# Takes env, a partner id; returns its customer class from tags like "Class A" (company tags included), or None.
def customer_class(env, partner_id):
    partner = get(env, "res.partner", "read", ids=[partner_id], fields=["category_id", "commercial_partner_id"])[0]
    tag_ids = set(partner["category_id"])
    if partner["commercial_partner_id"] and partner["commercial_partner_id"][0] != partner_id:
        tag_ids |= set(get(env, "res.partner", "read", ids=[partner["commercial_partner_id"][0]],
                           fields=["category_id"])[0]["category_id"])
    names = [t["name"] for t in get(env, "res.partner.category", "read", ids=sorted(tag_ids), fields=["name"])]
    return next((n for n in sorted(names) if CLASS_TAG.match(n)), None)


# Takes env, an MO dict and the time zone; returns its linked sales order (Odoo's native link), or None.
def sales_order(env, production, tz):
    references = get(env, "stock.reference", "read", ids=production["reference_ids"], fields=["sale_ids"])
    ids = {sid for r in references for sid in r["sale_ids"]}
    if production["sale_line_id"]:
        ids |= {get(env, "sale.order.line", "read", ids=[production["sale_line_id"][0]], fields=["order_id"])[0]["order_id"][0]}
    orders = get(env, "sale.order", "read", ids=sorted(ids),
                 fields=["name", "partner_id", "commitment_date", "expected_date", "state"])
    orders = [o for o in orders if o["state"] != "cancel"]
    if not orders:
        return None
    so = min(orders, key=lambda o: o["commitment_date"] or o["expected_date"] or "9999")  # earliest if several
    return {"reference": so["name"], "customer": so["partner_id"][1],
            "customer_class": customer_class(env, so["partner_id"][0]),
            "delivery_date": local_date(so["commitment_date"] or so["expected_date"], tz)}


# Takes env, the component id and the time zone; returns one entry per open MO consuming it, earliest first.
def demands(env, product_id, tz):
    moves = rows(env, "stock.move", [("product_id", "=", product_id), ("raw_material_production_id", "!=", False),
                                     OPEN_MOVE], ["raw_material_production_id", "product_qty"])
    needed = {}
    for move in moves:
        mo = move["raw_material_production_id"][0]
        needed[mo] = needed.get(mo, 0.0) + move["product_qty"]
    productions = get(env, "mrp.production", "read", ids=sorted(needed),
                      fields=["name", "product_id", "product_qty", "state", "date_start", "date_finished",
                              "reference_ids", "sale_line_id"])
    result = []
    for mo in sorted(productions, key=lambda p: p["date_start"] or ""):
        start, finish = (datetime.strptime(mo[f], "%Y-%m-%d %H:%M:%S") if mo[f] else None
                         for f in ("date_start", "date_finished"))
        result.append({
            "reference": mo["name"], "product": mo["product_id"][1], "product_quantity": num(mo["product_qty"]),
            "status": mo["state"], "quantity_needed": num(needed[mo["id"]]),
            "planned_start": local_date(mo["date_start"], tz),
            "production_days": num((finish - start).total_seconds() / 86400) if start and finish else None,
            "other_components_available": other_components_available(env, mo["id"], product_id),
            "sales_order": sales_order(env, mo, tz),
        })
    return result


# Takes env, component, its stock-unit factor, PO vendor, current price per stock unit and currency info;
# returns the other vendors, prices per stock unit in the company currency.
def alternatives(env, product, stock_factor, vendor_id, current_price, company_currency, rates):
    template = get(env, "product.product", "read", ids=[product], fields=["product_tmpl_id"])[0]["product_tmpl_id"][0]
    sellers = rows(env, "product.supplierinfo",
                   [("product_tmpl_id", "=", template), "|", ("product_id", "=", False), ("product_id", "=", product)],
                   ["partner_id", "price", "currency_id", "delay", "min_qty", "product_uom_id"], order="sequence, price")
    vendor_root = get(env, "res.partner", "read", ids=[vendor_id], fields=["commercial_partner_id"])[0]["commercial_partner_id"][0]
    result = []
    for seller in sellers:
        root = get(env, "res.partner", "read", ids=[seller["partner_id"][0]], fields=["commercial_partner_id"])[0]
        if root["commercial_partner_id"][0] == vendor_root:
            continue
        per_unit = (uom_factor(env, seller["product_uom_id"][0]) if seller["product_uom_id"] else stock_factor) / stock_factor
        price = convert(seller["price"], seller["currency_id"][0], company_currency, rates) / per_unit
        result.append({"vendor": seller["partner_id"][1], "unit_price": num(price),
                       "extra_unit_price": num(price - current_price), "lead_time_days": seller["delay"],
                       "minimum_quantity": num(seller["min_qty"] * per_unit)})
    return result


# Takes env, a PO reference and an optional component filter; returns the impact as a dict (or an "error" dict).
def build(env, reference, component=None):
    tz, company_currency, code, rates = setup(env)
    found = purchase_lines(env, reference, component)
    if isinstance(found, dict):
        return found
    po, lines = found
    product = get(env, "product.product", "read", ids=[lines[0]["product_id"][0]],
                  fields=["display_name", "qty_available", "incoming_qty", "outgoing_qty", "uom_id"])[0]
    stock_factor = uom_factor(env, product["uom_id"][0])
    line = lines[0]  # price per purchase unit -> per stock unit (e.g. per dozen -> per unit)
    per_stock_unit = line["price_unit"] * line["product_qty"] / line["product_uom_qty"] if line["product_uom_qty"] else line["price_unit"]
    current_price = convert(per_stock_unit, po["currency_id"][0], company_currency, rates)
    impact = {
        "purchase_order": {
            "reference": po["name"], "status": PO_STATUS.get(po["state"], po["state"]),
            "vendor": po["partner_id"][1], "component": product["display_name"], "unit": product["uom_id"][1],
            "quantity": num(sum(l["product_uom_qty"] for l in lines)),
            "quantity_received": num(sum(l["qty_received"] for l in lines)),
            "unit_price": num(current_price),
            "planned_receipt": min(filter(None, (local_date(l["date_planned"], tz) for l in lines)), default=None),
            "notes": notes(env, po["id"], tz),
        },
        "expected_arrivals": expected_arrivals(env, lines, tz),
        "component": {"on_hand": num(product["qty_available"]), "incoming": num(product["incoming_qty"]),
                      "required": num(product["outgoing_qty"])},
        "demands": demands(env, product["id"], tz),
        "alternative_sources": alternatives(env, product["id"], stock_factor, po["partner_id"][0], current_price,
                                            company_currency, rates),
        "currency": code,
        "today": datetime.now(tz).date().isoformat(),
    }
    impact["warnings"] = warnings(impact)
    return impact


# Takes a PO reference, an optional component name or code and an optional env (e.g. a department's key);
# returns the delay impact as a dict, never raising.
def get_delay_impact(po_reference, component=None, env=None):
    try:
        return build(env or load_env(), po_reference.strip(), component)
    except SystemExit as error:  # client.call exits on HTTP errors; report them instead
        return {"error": str(error.code)}
    except Exception as error:  # e.g. Odoo unreachable or .env missing
        return {"error": f"{type(error).__name__}: {error}"}


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        print(json.dumps({"error": "usage: python3 impact.py <purchase order reference> [component]"}))
    else:
        print(json.dumps(get_delay_impact(*sys.argv[1:]), indent=2, ensure_ascii=False))
