"""Create (or --reset) the NEXUS-DEMO supplier-delay scenario in Odoo 19 through the JSON-2 API.

Usage:  python3 seed_scenario.py          create the scenario (refuses if it already exists)
        python3 seed_scenario.py --reset  remove it again (delete, or cancel + archive if needed)

Every date is an offset from D0, the Monday after the day the script runs, so each date falls on
the same weekday on every run and never on a weekend. All prices use the company currency.
Module A and Module B use Odoo's native make-to-order flow: confirming a sales order makes Odoo
create the manufacturing order itself, linked to the order and to its delivery. Both are built on
the work center "Assembly Line 1" (Mon-Fri, one order at a time, 2 working days per order), which
also gets a preventive maintenance job. The supplier's real dates go to revised_arrivals.json.
"""
import argparse
import json
import pathlib
import sys
from datetime import date, timedelta

from client import call, load_env

TAG = "NEXUS-DEMO"
TODAY = date.today()
D0 = TODAY + timedelta(days=7 - TODAY.weekday())  # the Monday after today (a week later if today is Monday)
RECEIPT, FIRST_60, LAST_40, DELIVERY_A, DELIVERY_B = 2, 4, 18, 9, 11  # offsets from D0 (Wed, Fri, Fri, Wed, Fri)
MANUFACTURING_DAYS = 2  # BoM lead time: Odoo starts each MO 2 days before its delivery (Mon, Wed)
MAINTENANCE, MAINTENANCE_DAYS = 21, 2  # preventive job on the line: D0+21 and D0+22 (Mon, Tue)
LINE = "Assembly Line 1"
HERE = pathlib.Path(__file__).parent
EQUIPMENT = json.loads((HERE / "line_equipment.json").read_text())["lines"][LINE]["equipment"][0]
ARRIVALS_FILE = HERE / "revised_arrivals.json"
ALL = {"active_test": False}  # also find archived records
MTO_MARKER = "nexus_demo.unarchived_mto_route"  # system parameter: set when this script unarchived MTO

# Every model/field the script writes or searches; checked with fields_get before anything is created.
FIELDS = {
    "crm.tag": ["name"],
    "product.tag": ["name"],
    "res.partner.category": ["name", "parent_id"],
    "res.partner": ["name", "is_company", "category_id", "supplier_rank", "customer_rank"],
    "res.users": ["company_id"],
    "res.company": ["currency_id"],
    "product.template": ["name", "type", "is_storable", "sale_ok", "purchase_ok", "list_price",
                         "standard_price", "product_tag_ids", "seller_ids", "product_variant_id", "route_ids"],
    "product.supplierinfo": ["partner_id", "price", "currency_id", "delay", "sequence"],
    "mrp.bom": ["product_tmpl_id", "product_qty", "type", "code", "produce_delay", "bom_line_ids"],
    "mrp.bom.line": ["product_id", "product_qty"],
    "sale.order": ["partner_id", "commitment_date", "tag_ids", "order_line", "name", "locked",
                   "picking_ids", "mrp_production_ids"],
    "sale.order.line": ["product_id", "product_uom_qty"],
    "mrp.production": ["product_id", "product_qty", "origin", "date_start", "name", "state"],
    "purchase.order": ["partner_id", "currency_id", "origin", "order_line", "name", "picking_ids"],
    "purchase.order.line": ["product_id", "product_qty", "price_unit", "date_planned"],
    "stock.picking": ["origin"],
    "stock.reference": ["name"],
    "stock.route": ["active"],
    "ir.model.data": ["module", "name", "res_id"],
    "mrp.workcenter": ["name", "code", "tag_ids", "resource_calendar_id", "capacity_ids", "time_start", "time_stop"],
    "mrp.workcenter.tag": ["name"],
    "mrp.workcenter.capacity": ["workcenter_id", "product_id", "capacity"],
    "mrp.routing.workcenter": ["name", "bom_id", "workcenter_id", "time_mode", "time_cycle_manual"],
    "resource.calendar": ["hours_per_day"],
    "maintenance.equipment": ["name", "serial_no", "maintenance_team_id"],
    "maintenance.request": ["name", "equipment_id", "maintenance_type", "schedule_date", "schedule_end"],
}


# Takes an offset in days from D0; returns that date.
def day(offset):
    return D0 + timedelta(days=offset)


# Takes an offset from D0; returns that day at 08:00 UTC as an Odoo datetime string.
def at(offset):
    return f"{day(offset)} 08:00:00"


# Takes an offset from D0; returns the date written for the note, e.g. "Wed 18 Nov".
def say(offset):
    return f"{day(offset):%a %d %b}"


# Takes env, model, method and named params; returns (True, result) or (False, error text) instead of exiting.
def try_call(env, model, method, **params):
    try:
        return True, call(env, model, method, **params)
    except SystemExit as error:  # client.call exits with Odoo's error message
        return False, str(error.code)


# Takes env; returns nothing, exits listing any model/field missing from the running instance.
def check_fields(env):
    missing = []
    for model, fields in FIELDS.items():
        ok, existing = try_call(env, model, "fields_get", attributes=["type"])
        missing += [f"{model} (model)"] if not ok else [f"{model}.{f}" for f in fields if f not in existing]
    if missing:
        sys.exit("Not found in this Odoo instance: " + ", ".join(missing))


# Takes env, a model and a domain; returns the ids of matching records, archived ones included.
def find(env, model, domain):
    return call(env, model, "search", domain=domain, context=ALL)


# Takes env, a model and a dict of values; returns the id of the new record.
def create(env, model, values):
    return call(env, model, "create", vals_list=[values])[0]


# Takes env, a model and an id; returns the record's display name (its Odoo reference).
def name_of(env, model, record_id):
    return call(env, model, "read", ids=[record_id], fields=["display_name"])[0]["display_name"]


# Takes env and a module + XML id; returns the database id it points to.
def xmlid(env, module, name):
    rows = call(env, "ir.model.data", "search_read", domain=[("module", "=", module), ("name", "=", name)],
                fields=["res_id"])
    if not rows:
        sys.exit(f"{module}.{name} not found")
    return rows[0]["res_id"]


# Takes env; returns (id, code) of the API user's company currency, e.g. (1, "USD").
def company_currency(env):
    uid = call(env, "res.users", "context_get")["uid"]
    company = call(env, "res.users", "read", ids=[uid], fields=["company_id"])[0]["company_id"][0]
    return tuple(call(env, "res.company", "read", ids=[company], fields=["currency_id"])[0]["currency_id"])


# Takes env; returns the id of Odoo's "Replenish on Order (MTO)" route, unarchiving it (and noting so) if needed.
def mto_route(env):
    route = xmlid(env, "stock", "route_warehouse0_mto")
    if not call(env, "stock.route", "read", ids=[route], fields=["active"], context=ALL)[0]["active"]:
        call(env, "ir.config_parameter", "set_param", key=MTO_MARKER, value="1")
        call(env, "stock.route", "write", ids=[route], vals={"active": True})
    return route


# Takes env; returns a dict of the NEXUS-DEMO tag ids (sales, products, contacts, Class A, Class C).
def create_tags(env):
    contacts = create(env, "res.partner.category", {"name": TAG})
    return {
        "sale": create(env, "crm.tag", {"name": TAG}),
        "product": create(env, "product.tag", {"name": TAG}),
        "contact": contacts,
        "class_a": create(env, "res.partner.category", {"name": "Class A", "parent_id": contacts}),
        "class_c": create(env, "res.partner.category", {"name": "Class C", "parent_id": contacts}),
    }


# Takes env, a name, a contact tag id and "supplier" or "customer"; returns the new company's id.
def create_partner(env, name, tag_id, role):
    return create(env, "res.partner", {"name": name, "is_company": True,
                                       "category_id": [(6, 0, [tag_id])], f"{role}_rank": 1})


# Takes env and a product.template id; returns the id of its single product.product variant.
def variant_of(env, template_id):
    return call(env, "product.template", "read", ids=[template_id], fields=["product_variant_id"])[0]["product_variant_id"][0]


# Takes env, the tags, both vendor ids and the currency id; returns the CB-100 variant id.
def create_component(env, tags, main_vendor, alt_vendor, currency):
    template = create(env, "product.template", {
        "name": "CB-100", "type": "consu", "is_storable": True, "sale_ok": False, "purchase_ok": True,
        "standard_price": 30.0, "product_tag_ids": [(6, 0, [tags["product"]])],
        "seller_ids": [
            (0, 0, {"partner_id": main_vendor, "price": 30.0, "currency_id": currency, "delay": RECEIPT, "sequence": 1}),
            (0, 0, {"partner_id": alt_vendor, "price": 42.0, "currency_id": currency, "delay": 6, "sequence": 2}),
        ],
    })
    return variant_of(env, template)


# Takes env; returns (work center id, hours per working day) for "Assembly Line 1" on the company calendar.
def create_line(env):
    uid = call(env, "res.users", "context_get")["uid"]
    company = call(env, "res.users", "read", ids=[uid], fields=["company_id"])[0]["company_id"][0]
    calendar = call(env, "res.company", "read", ids=[company], fields=["resource_calendar_id"])[0]["resource_calendar_id"][0]
    tag = create(env, "mrp.workcenter.tag", {"name": TAG})
    line = create(env, "mrp.workcenter", {"name": LINE, "code": TAG, "tag_ids": [(6, 0, [tag])],
                                           "resource_calendar_id": calendar, "time_start": 0, "time_stop": 0})
    return line, call(env, "resource.calendar", "read", ids=[calendar], fields=["hours_per_day"])[0]["hours_per_day"]


# Takes env, the tags, a name, a sale price, the component, MTO route, line id and hours per day;
# returns (variant id, BoM id). One order of any size takes MANUFACTURING_DAYS working days on the line.
def create_finished(env, tags, name, price, component, mto, line, hours_per_day):
    template = create(env, "product.template", {
        "name": name, "type": "consu", "is_storable": True, "sale_ok": True, "purchase_ok": False,
        "list_price": price, "product_tag_ids": [(6, 0, [tags["product"]])],
        "route_ids": [(6, 0, [mto])],  # make-to-order; manufacturing comes from the warehouse + BoM
    })
    variant = variant_of(env, template)
    create(env, "mrp.workcenter.capacity", {"workcenter_id": line, "product_id": variant, "capacity": 1000})
    bom = create(env, "mrp.bom", {
        "product_tmpl_id": template, "product_qty": 1, "type": "normal", "code": TAG,
        "produce_delay": MANUFACTURING_DAYS,
        "bom_line_ids": [(0, 0, {"product_id": component, "product_qty": 1})],
        "operation_ids": [(0, 0, {"name": "Assembly", "workcenter_id": line, "time_mode": "manual",
                                  "time_cycle_manual": MANUFACTURING_DAYS * hours_per_day * 60})],
    })
    return variant, bom


# Takes env; returns (equipment id, maintenance job id) for the line's preventive job. Odoo computes the
# job's duration from start to end, so the end is set to 16:00 UTC (17:00 in Europe) on its last working day.
def create_maintenance(env):
    equipment = create(env, "maintenance.equipment", {"name": EQUIPMENT, "serial_no": f"{TAG}-AL1"})
    job = create(env, "maintenance.request", {
        "name": f"Preventive maintenance – {EQUIPMENT}", "equipment_id": equipment,
        "maintenance_type": "preventive", "schedule_date": at(MAINTENANCE),
        "schedule_end": f"{day(MAINTENANCE + MAINTENANCE_DAYS - 1)} 16:00:00",
    })
    body = (
        f"<p>Vibration on the main drive keeps going up. It was 4.2 mm/s three weeks ago, "
        f"6.8 mm/s on this morning's round. Most likely the drive bearings.</p>"
        f"<p>Bearing replacement booked for <b>{say(MAINTENANCE)}</b> and <b>{say(MAINTENANCE + 1)}</b>, "
        f"line stopped both days.</p>"
        f"<p>We can move it if production really needs the line, but it should not slip by more than "
        f"one week. After that I don't want to run the drive any more.</p>"
    )
    call(env, "maintenance.request", "message_post", ids=[job], body=body, body_is_html=True,
         message_type="comment", subtype_xmlid="mail.mt_note")
    return equipment, job


# Takes the PO reference; returns the path of revised_arrivals.json, written with the supplier's real dates.
def write_revised_arrivals(po_name):
    data = {"purchase_order": po_name, "component": "CB-100", "source": f"supplier call, note on {po_name}",
            "arrivals": [{"quantity": 60, "date": day(FIRST_60).isoformat()},
                         {"quantity": 40, "date": day(LAST_40).isoformat()}]}
    ARRIVALS_FILE.write_text(json.dumps(data, indent=2) + "\n")
    return ARRIVALS_FILE


# Takes the MO start dates; returns nothing, prints every scenario date with its offset and weekday.
def print_date_table(start_a, start_b):
    events = [
        ("D0 (anchor)", day(0)), ("Planned receipt, 100 pcs (Odoo)", day(RECEIPT)),
        ("60 pcs actually arrive", day(FIRST_60)), ("Module A production starts (Odoo)", start_a),
        ("Module A delivery, Alfa (Class A)", day(DELIVERY_A)), ("Module B production starts (Odoo)", start_b),
        ("Module B delivery, Beta (Class C)", day(DELIVERY_B)), ("40 pcs actually arrive", day(LAST_40)),
        ("Maintenance day 1", day(MAINTENANCE)), ("Maintenance day 2", day(MAINTENANCE + 1)),
        ("Module B if started after the 40 pcs, day 1", day(LAST_40 + 3)),
        ("Module B if started after the 40 pcs, day 2", day(LAST_40 + 4)),
    ]
    print("\n  Date table" + " " * 40 + "offset  date        weekday")
    for label, when in events:
        print(f"  {label:<50} D0+{(when - D0).days:<3} {when}  {when:%A}")


# Takes env, the tags, customer, product, quantity and delivery offset; returns (SO id, its MO ids).
def create_sale(env, tags, customer, product, qty, offset):
    order = create(env, "sale.order", {
        "partner_id": customer, "commitment_date": at(offset), "tag_ids": [(6, 0, [tags["sale"]])],
        "order_line": [(0, 0, {"product_id": product, "product_uom_qty": qty})],
    })
    call(env, "sale.order", "action_confirm", ids=[order])
    productions = call(env, "sale.order", "read", ids=[order], fields=["mrp_production_ids"])[0]["mrp_production_ids"]
    if len(productions) != 1:
        sys.exit(f"Expected Odoo to create 1 manufacturing order for {name_of(env, 'sale.order', order)}, "
                 f"got {len(productions)}. Run --reset and check the MTO route.")
    return order, productions


# Takes env, vendor, component and currency ids; returns the confirmed PO's id (100 pcs at 30, receipt D0+2).
def create_purchase(env, vendor, component, currency):
    order = create(env, "purchase.order", {
        "partner_id": vendor, "currency_id": currency, "origin": TAG,
        "order_line": [(0, 0, {"product_id": component, "product_qty": 100, "price_unit": 30.0,
                               "date_planned": at(RECEIPT)})],
    })
    call(env, "purchase.order", "button_confirm", ids=[order])
    return order


# Takes env, the PO id, its reference and the vendor name; returns the id of the posted chatter note.
def post_supplier_note(env, order, po_name, vendor):
    body = (
        f"<p><b>Call with {vendor} today</b> about {po_name} (100 pcs CB-100, due {say(RECEIPT)}).</p>"
        f"<p>They can't ship the full quantity on time:</p>"
        f"<ul><li><b>60 pcs</b> confirmed for <b>{say(FIRST_60)}</b></li>"
        f"<li><b>40 pcs</b> remaining, now for <b>{say(LAST_40)}</b></li></ul>"
        f"<p>Receipt date not updated in Odoo yet. Calling them back next week to see if they can pull "
        f"the 40 pcs in.</p>"
    )
    return call(env, "purchase.order", "message_post", ids=[order], body=body, body_is_html=True,
                message_type="comment", subtype_xmlid="mail.mt_note")[0]


# Takes env and an MO id; returns its planned start as a date, warning if Odoo put it on a weekend.
def mo_start(env, production):
    start = date.fromisoformat(call(env, "mrp.production", "read", ids=[production], fields=["date_start"])[0]["date_start"][:10])
    if start.weekday() >= 5:
        print(f"Warning: Odoo planned {name_of(env, 'mrp.production', production)} to start on a {start:%A}.")
    return start


# Takes env; returns nothing, creates the whole scenario and prints each record with its Odoo reference.
def seed(env):
    check_fields(env)
    if find(env, "product.tag", [("name", "=", TAG)]) or find(env, "res.partner.category", [("name", "=", TAG)]):
        sys.exit(f"A {TAG} scenario already exists. Run with --reset first.")
    (currency, code), mto = company_currency(env), mto_route(env)
    tags = create_tags(env)
    line, hours_per_day = create_line(env)
    main_vendor = create_partner(env, "Circuitech Components", tags["contact"], "supplier")
    alt_vendor = create_partner(env, "Rapid PCB Supply", tags["contact"], "supplier")
    component = create_component(env, tags, main_vendor, alt_vendor, currency)
    module_a, bom_a = create_finished(env, tags, "Module A", 95.0, component, mto, line, hours_per_day)
    module_b, bom_b = create_finished(env, tags, "Module B", 120.0, component, mto, line, hours_per_day)
    alfa = create_partner(env, "Alfa Automation", tags["class_a"], "customer")
    beta = create_partner(env, "Beta Industrie", tags["class_c"], "customer")
    so_a, (mo_a,) = create_sale(env, tags, alfa, module_a, 60, DELIVERY_A)
    so_b, (mo_b,) = create_sale(env, tags, beta, module_b, 40, DELIVERY_B)
    so_a_name, so_b_name = name_of(env, "sale.order", so_a), name_of(env, "sale.order", so_b)
    po = create_purchase(env, main_vendor, component, currency)
    po_name = name_of(env, "purchase.order", po)
    note = post_supplier_note(env, po, po_name, "Circuitech Components")
    equipment, job = create_maintenance(env)
    arrivals_file = write_revised_arrivals(po_name)
    when = lambda d: f"{d:%a %Y-%m-%d}"
    rows = [
        ("Tags", f"{TAG} (sales, product, contact), {TAG} / Class A, {TAG} / Class C"),
        ("Main vendor", name_of(env, "res.partner", main_vendor) + f" — CB-100 at 30 {code}, {RECEIPT} days"),
        ("Alternative vendor", name_of(env, "res.partner", alt_vendor) + f" — CB-100 at 42 {code}, 6 days"),
        ("Component", name_of(env, "product.product", component) + " — storable, 0 on hand"),
        ("Finished product", name_of(env, "product.product", module_a) + f" — BoM {name_of(env, 'mrp.bom', bom_a)}, MTO"),
        ("Finished product", name_of(env, "product.product", module_b) + f" — BoM {name_of(env, 'mrp.bom', bom_b)}, MTO"),
        ("Customer", "Alfa Automation — tag Class A"),
        ("Customer", "Beta Industrie — tag Class C"),
        ("Sales order", f"{so_a_name} — 60 Module A at 95 {code}, delivery {when(day(DELIVERY_A))}"),
        ("Sales order", f"{so_b_name} — 40 Module B at 120 {code}, delivery {when(day(DELIVERY_B))}"),
        ("Manufacturing order", f"{name_of(env, 'mrp.production', mo_a)} — created by Odoo from {so_a_name}, "
                                f"start {when(mo_start(env, mo_a))}"),
        ("Manufacturing order", f"{name_of(env, 'mrp.production', mo_b)} — created by Odoo from {so_b_name}, "
                                f"start {when(mo_start(env, mo_b))}"),
        ("Purchase order", f"{po_name} — 100 CB-100 from Circuitech at 30 {code}, receipt {when(day(RECEIPT))}"),
        ("Chatter note", f"on {po_name} (message #{note}): 60 pcs {when(day(FIRST_60))}, 40 pcs {when(day(LAST_40))}"),
        ("Production line", f"{name_of(env, 'mrp.workcenter', line)} — Mon-Fri, {hours_per_day:g} h/day, "
                            f"{MANUFACTURING_DAYS} working days per order"),
        ("Equipment", f"{name_of(env, 'maintenance.equipment', equipment)} — linked to the line by name"),
        ("Maintenance job", f"{name_of(env, 'maintenance.request', job)} — {when(day(MAINTENANCE))}, "
                            f"{MAINTENANCE_DAYS} working days, technician's note posted"),
        ("Revised arrivals", f"{arrivals_file.name} — 60 pcs {day(FIRST_60)}, 40 pcs {day(LAST_40)}"),
    ]
    print(f"{TAG} scenario created (run {TODAY}, D0 = {when(D0)}, prices in {code}):")
    for label, text in rows:
        print(f"  {label:<20} {text}")
    print_date_table(mo_start(env, mo_a), mo_start(env, mo_b))


# Takes env, a model, ids and an optional cancel method; returns what happened: deleted / archived / cancelled.
def remove(env, model, ids, cancel=None):
    if cancel:
        try_call(env, model, cancel, ids=ids)
    ok, error = try_call(env, model, "unlink", ids=ids)
    if ok and not find(env, model, [("id", "in", ids)]):
        return "deleted"
    if ok:  # e.g. Odoo archives a product that is still referenced instead of deleting it
        return "archived by Odoo (still referenced elsewhere)"
    if try_call(env, model, "write", ids=ids, vals={"active": False})[0]:
        return f"archived (could not delete: {error})"
    return f"{'cancelled' if cancel else 'left in place'} (could not delete: {error})"


# Takes env; returns a status line, re-archiving the MTO route only if this script unarchived it.
def restore_mto(env):
    if call(env, "ir.config_parameter", "get_param", key=MTO_MARKER) != "1":
        return None
    route = xmlid(env, "stock", "route_warehouse0_mto")
    call(env, "stock.route", "write", ids=[route], vals={"active": False})
    call(env, "ir.config_parameter", "set_param", key=MTO_MARKER, value=False)
    return "archived again (the scenario had unarchived it)"


# Takes env; returns nothing, removes every NEXUS-DEMO record and prints what was done to each group.
def reset(env):
    contact_tags = find(env, "res.partner.category", [("name", "=", TAG)])
    product_tags = find(env, "product.tag", [("name", "=", TAG)])
    sale_tags = find(env, "crm.tag", [("name", "=", TAG)])
    sales = find(env, "sale.order", [("tag_ids", "in", sale_tags)]) if sale_tags else []
    so_names = [r["name"] for r in call(env, "sale.order", "read", ids=sales, fields=["name"])]
    # The scenario's PO, plus any RFQ that nexus.py apply created for a scenario vendor (origin "NEXUS <id>").
    purchases = find(env, "purchase.order", ["|", ("origin", "=", TAG), ("partner_id.category_id", "child_of", contact_tags)]
                     if contact_tags else [("origin", "=", TAG)])
    po_names = [r["name"] for r in call(env, "purchase.order", "read", ids=purchases, fields=["name"])]
    templates = find(env, "product.template", [("product_tag_ids", "in", product_tags)]) if product_tags else []
    productions = find(env, "mrp.production", [("origin", "in", so_names)]) if so_names else []
    mo_names = [r["name"] for r in call(env, "mrp.production", "read", ids=productions, fields=["name"])]
    doc_names = so_names + po_names + mo_names
    pickings = find(env, "stock.picking", [("origin", "in", doc_names)]) if doc_names else []
    equipment = find(env, "maintenance.equipment", [("serial_no", "=", f"{TAG}-AL1")])
    line_tags = find(env, "mrp.workcenter.tag", [("name", "=", TAG)])
    steps = [
        ("Maintenance jobs", "maintenance.request", find(env, "maintenance.request", [("equipment_id", "in", equipment)]) if equipment else [], None),
        ("Equipment", "maintenance.equipment", equipment, None),
        ("Purchase orders", "purchase.order", purchases, "button_cancel"),
        ("Manufacturing orders", "mrp.production", productions, "action_cancel"),
        ("Sales orders", "sale.order", sales, "action_cancel"),
        ("Transfers", "stock.picking", pickings, "action_cancel"),
        ("Stock references", "stock.reference", find(env, "stock.reference", [("name", "in", doc_names)]) if doc_names else [], None),
        ("Bills of materials", "mrp.bom", find(env, "mrp.bom", [("code", "=", TAG)]), None),
        ("Line capacities", "mrp.workcenter.capacity", find(env, "mrp.workcenter.capacity", [("workcenter_id.code", "=", TAG)]), None),
        ("Products", "product.template", templates, None),
        ("Production line", "mrp.workcenter", find(env, "mrp.workcenter", [("code", "=", TAG)]), None),
        ("Line tag", "mrp.workcenter.tag", line_tags, None),
        ("Contacts", "res.partner", find(env, "res.partner", [("category_id", "child_of", contact_tags)]) if contact_tags else [], None),
        ("Contact tags", "res.partner.category", find(env, "res.partner.category", [("id", "child_of", contact_tags)]) if contact_tags else [], None),
        ("Product tag", "product.tag", product_tags, None),
        ("Sales tag", "crm.tag", sale_tags, None),
    ]
    for label, model, ids, cancel in steps:
        if ids:
            if model == "sale.order":  # a locked SO cannot be cancelled
                try_call(env, model, "action_unlock", ids=ids)
            print(f"  {label:<22} {len(ids):>2} {remove(env, model, ids, cancel)}")
    mto = restore_mto(env)
    if mto:
        print(f"  {'MTO route':<22}    {mto}")
    if ARRIVALS_FILE.exists():
        ARRIVALS_FILE.unlink()
        print(f"  {'Revised arrivals':<22}    {ARRIVALS_FILE.name} deleted")
    print(f"{TAG} scenario removed." if contact_tags or product_tags or sale_tags else f"No {TAG} scenario found.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="remove the NEXUS-DEMO scenario")
    args = parser.parse_args()
    reset(load_env()) if args.reset else seed(load_env())
