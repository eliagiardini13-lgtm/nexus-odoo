"""Print the current state of the NEXUS-DEMO scenario. Read-only: it never writes to Odoo."""
from datetime import datetime, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from client import call, load_env

TAG = "NEXUS-DEMO"
READ_ONLY = {"search_read", "read", "context_get"}  # the only methods this script may call


# Takes env, a model, a read-only method and named params; returns the result, refusing any other method,
# and any model outside env["allowed_models"] when the env sets one (a department's own domain).
def get(env, model, method, **params):
    if method not in READ_ONLY:
        raise RuntimeError(f"{method} is not read-only")
    if "allowed_models" in env and model not in env["allowed_models"]:
        raise PermissionError(f"{model} is outside this department's domain")
    return call(env, model, method, **params)


# Takes env, a model, a domain and field names; returns the matching records as dicts.
def rows(env, model, domain, fields, **params):
    return get(env, model, "search_read", domain=domain, fields=fields, **params)


# Takes an Odoo UTC datetime string (or False) and a time zone; returns it as local "YYYY-MM-DD HH:MM", or "-".
def local(value, tz):
    if not value:
        return "-"
    utc = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return utc.astimezone(tz).strftime("%Y-%m-%d %H:%M")


class _Text(HTMLParser):
    """Collects the text of an HTML chatter message, one line per paragraph or list item."""
    def __init__(self):
        super().__init__()
        self.parts = []

    # Takes a tag and its attributes; returns nothing, starts a new line (with a dash for list items).
    def handle_starttag(self, tag, attrs):
        self.parts.append({"p": "\n", "br": "\n", "li": "\n  - "}.get(tag, ""))

    # Takes a piece of text; returns nothing, keeps it.
    def handle_data(self, data):
        self.parts.append(data)


# Takes an HTML string; returns its plain text, one line per paragraph or list item, without blank lines.
def text_of(html):
    parser = _Text()
    parser.feed(html or "")
    return "\n".join(line.rstrip() for line in "".join(parser.parts).splitlines() if line.strip())


# Takes an HTML string; returns its plain text, indented for the report.
def plain(html):
    return "\n".join("    " + line for line in text_of(html).splitlines())


# Takes env and the time zone; returns nothing, prints the purchase order(s) and their chatter notes.
def show_purchases(env, tz):
    for po in rows(env, "purchase.order", [("origin", "=", TAG)], ["name", "partner_id", "state", "order_line", "picking_ids"]):
        print(f"PURCHASE ORDER {po['name']}  ({po['state']})")
        print(f"  Vendor:            {po['partner_id'][1]}")
        for line in get(env, "purchase.order.line", "read", ids=po["order_line"],
                        fields=["product_id", "product_qty", "qty_received", "date_planned"]):
            print(f"  Quantity:          {line['product_qty']:g} {line['product_id'][1]} (received {line['qty_received']:g})")
            print(f"  Planned receipt:   {local(line['date_planned'], tz)}")
        for picking in get(env, "stock.picking", "read", ids=po["picking_ids"], fields=["name", "scheduled_date", "state"]):
            print(f"  Receipt {picking['name']}: scheduled {local(picking['scheduled_date'], tz)} ({picking['state']})")
        notes = rows(env, "mail.message", [("model", "=", "purchase.order"), ("res_id", "=", po["id"]),
                                           ("message_type", "=", "comment")],
                     ["date", "author_id", "body"], order="date asc")
        for note in notes:
            author = note["author_id"][1] if note["author_id"] else "?"
            print(f"  Chatter note ({local(note['date'], tz)}, {author}):\n{plain(note['body'])}")
        print()


# Takes env; returns nothing, prints CB-100's on-hand, incoming and required quantities.
def show_component(env):
    for product in rows(env, "product.product", [("product_tag_ids.name", "=", TAG), ("name", "=", "CB-100")],
                        ["display_name", "qty_available", "incoming_qty", "outgoing_qty", "virtual_available"]):
        print(f"COMPONENT {product['display_name']}")
        print(f"  On hand:           {product['qty_available']:g}")
        print(f"  Incoming:          {product['incoming_qty']:g}")
        print(f"  Required:          {product['outgoing_qty']:g}")
        print(f"  Forecast:          {product['virtual_available']:g}\n")


# Takes env, the time zone and the SO references; returns nothing, prints each manufacturing order.
def show_productions(env, tz, so_names):
    for mo in rows(env, "mrp.production", [("origin", "in", so_names)],
                   ["name", "origin", "state", "product_id", "product_qty", "date_start",
                    "components_availability_state", "components_availability"], order="name"):
        print(f"MANUFACTURING ORDER {mo['name']}  ({mo['state']}, source {mo['origin']})")
        print(f"  Product:           {mo['product_qty']:g} x {mo['product_id'][1]}")
        print(f"  Planned start:     {local(mo['date_start'], tz)}")
        print(f"  Component:         {mo['components_availability_state']} ({mo['components_availability'] or '-'})\n")


# Takes env, a partner id; returns the names of its contact tags, e.g. "Class A".
def customer_class(env, partner_id):
    partner = get(env, "res.partner", "read", ids=[partner_id], fields=["category_id"])[0]
    tags = get(env, "res.partner.category", "read", ids=partner["category_id"], fields=["name"])
    return ", ".join(t["name"] for t in tags if t["name"] != TAG) or "-"


# Takes env; returns the NEXUS-DEMO sales orders as dicts, sorted by reference.
def sales(env):
    return rows(env, "sale.order", [("tag_ids.name", "=", TAG)],
                ["name", "state", "partner_id", "order_line", "commitment_date", "mrp_production_ids"], order="name")


# Takes env, the time zone and the sales orders; returns nothing, prints each one.
def show_sales(env, tz, orders):
    for so in orders:
        print(f"SALES ORDER {so['name']}  ({so['state']})")
        print(f"  Customer:          {so['partner_id'][1]} ({customer_class(env, so['partner_id'][0])})")
        for line in get(env, "sale.order.line", "read", ids=so["order_line"],
                        fields=["product_id", "product_uom_qty", "qty_delivered"]):
            print(f"  Quantity:          {line['product_uom_qty']:g} {line['product_id'][1]} (delivered {line['qty_delivered']:g})")
        print(f"  Delivery date:     {local(so['commitment_date'], tz)}")
        linked = get(env, "mrp.production", "read", ids=so["mrp_production_ids"], fields=["name"])
        print(f"  Linked MO:         {', '.join(mo['name'] for mo in linked) or '-'}\n")


# Takes nothing; returns nothing, prints the whole scenario in plain text.
def main():
    env = load_env()
    tz = ZoneInfo(get(env, "res.users", "context_get").get("tz") or "UTC")
    print(f"NEXUS-DEMO scenario — {datetime.now(tz):%Y-%m-%d %H:%M} ({tz.key})\n")
    show_purchases(env, tz)
    show_component(env)
    orders = sales(env)
    show_productions(env, tz, [so["name"] for so in orders])
    show_sales(env, tz, orders)


if __name__ == "__main__":
    main()
