"""Odoo write adapter for NEXUS: the only place that writes, and only actions the Fence cleared.

Each write uses the API key of the department that owns the record (config/fence.json "record_owners"),
then reads the record back through the read-only guard and compares it with what was intended.
Supported: chatter notes and alerts, moving a maintenance job, a draft RFQ (never confirmed), and a
sales order's promised date. Times in actions are local (the department user's time zone).
"""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from client import call
from show_scenario import get, rows, text_of
from views._base import department_env
from views import maintenance as maintenance_view, production as production_view, purchasing as purchasing_view

MODELS = {"purchase_order": "purchase.order", "production_order": "mrp.production",
          "sales_order": "sale.order", "maintenance_job": "maintenance.request"}
READS = {"purchasing": purchasing_view.MODELS, "production": production_view.MODELS + ["mail.message"],
         "maintenance": maintenance_view.MODELS}


# Takes a local "YYYY-MM-DD HH:MM" string and a time zone; returns the Odoo UTC datetime string.
def to_utc(local, tz):
    moment = datetime.strptime(local[:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# Takes an Odoo UTC datetime string and a time zone; returns local "YYYY-MM-DD HH:MM".
def to_local(value, tz):
    moment = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return moment.astimezone(tz).strftime("%Y-%m-%d %H:%M")


class OdooWriter:
    """Writes cleared actions with the owning department's key and verifies them by reading back."""

    # Takes the record owners map from config/fence.json; returns nothing.
    def __init__(self, owners):
        self.owners = owners

    # Takes a record type; returns (env with the owner's key, owner's time zone).
    def env(self, record_type):
        owner = self.owners[record_type]
        env = department_env(owner, READS[owner])
        return env, ZoneInfo(get(env, "res.users", "context_get").get("tz") or "UTC")

    # Takes env and a neutral record pointer; returns the Odoo id of that record, or raises if it is not found.
    def resolve(self, env, pointer):
        model, reference = MODELS[pointer["type"]], pointer["reference"]
        if pointer["type"] == "maintenance_job":  # "MR-<id>", and the title must still match (match by name)
            found = rows(env, model, [("id", "=", int(reference.split("-")[1]))], ["name"])
            if not found or found[0]["name"] != pointer.get("title", found[0]["name"]):
                raise LookupError(f"maintenance job {reference} not found under its title")
            return found[0]["id"]
        found = rows(env, model, [("name", "=", reference)], ["id"])
        if not found:
            raise LookupError(f"{pointer['type']} {reference} not found")
        return found[0]["id"]

    # Takes a cleared action; returns {"ok", "intended", "found"} after writing it and reading it back.
    def execute(self, action):
        if "fence" not in action or action["fence"]["level"] == "sigma2" or not action.get("cleared"):
            raise PermissionError("no write without a Fence verdict that clears it")
        handler = {"note": self.note, "alert": self.note, "move_maintenance": self.move_maintenance,
                   "create_draft_rfq": self.create_draft_rfq, "change_promised_date": self.change_promised_date}
        return handler[action["kind"]](action)

    # Takes a note or alert action; returns the comparison after posting it on the record.
    def note(self, action):
        env, _ = self.env(action["record"]["type"])
        model, record_id = MODELS[action["record"]["type"]], self.resolve(env, action["record"])
        message = call(env, model, "message_post", ids=[record_id], body=action["text"],
                       message_type="comment", subtype_xmlid="mail.mt_note")
        message_id = message[0] if isinstance(message, list) else message
        found = rows(env, "mail.message", [("id", "=", message_id)], ["model", "res_id", "body"])
        got = {"model": found[0]["model"], "res_id": found[0]["res_id"], "text": text_of(found[0]["body"])} if found else {}
        intended = {"model": model, "res_id": record_id, "text": action["text"]}
        return {"ok": got == intended, "intended": intended, "found": got}

    # Takes a move_maintenance action; returns the comparison after moving the job's start and end.
    def move_maintenance(self, action):
        env, tz = self.env("maintenance_job")
        job = self.resolve(env, action["record"])
        call(env, "maintenance.request", "write", ids=[job],
             vals={"schedule_date": to_utc(action["new_start"], tz), "schedule_end": to_utc(action["new_end"], tz)})
        found = rows(env, "maintenance.request", [("id", "=", job)], ["schedule_date", "schedule_end", "archive"])
        got = {"start": to_local(found[0]["schedule_date"], tz), "end": to_local(found[0]["schedule_end"], tz),
               "archived": found[0]["archive"]} if found else {}
        intended = {"start": action["new_start"][:16], "end": action["new_end"][:16], "archived": False}
        return {"ok": got == intended, "intended": intended, "found": got}

    # Takes a create_draft_rfq action; returns the comparison after creating the RFQ as a draft (never confirmed).
    def create_draft_rfq(self, action):
        env, tz = self.env("purchase_order")
        vendor = rows(env, "res.partner", [("name", "=", action["vendor"])], ["id"])
        code = re.match(r"^\[(.+?)\] ", action["component"])
        product = rows(env, "product.product", [("default_code", "=", code.group(1))] if code
                       else [("name", "=", action["component"])], ["id"])
        if not vendor or not product:
            raise LookupError(f"vendor {action['vendor']!r} or component {action['component']!r} not found")
        expected = to_utc(f"{action['expected_date']} 09:00", tz)
        rfq = call(env, "purchase.order", "create", vals_list=[{
            "partner_id": vendor[0]["id"], "origin": f"NEXUS {action.get('decision_id', '')}".strip(),
            "order_line": [(0, 0, {"product_id": product[0]["id"], "product_qty": action["quantity"],
                                   "price_unit": action["unit_price"], "date_planned": expected})]}])[0]
        po = get(env, "purchase.order", "read", ids=[rfq], fields=["name", "state", "partner_id", "order_line"])[0]
        line = get(env, "purchase.order.line", "read", ids=po["order_line"][:1],
                   fields=["product_id", "product_qty", "price_unit", "date_planned"])
        got = {"state": po["state"], "vendor": po["partner_id"][1], "product": line[0]["product_id"][0] if line else None,
               "quantity": line[0]["product_qty"] if line else None, "unit_price": line[0]["price_unit"] if line else None,
               "date": to_local(line[0]["date_planned"], tz)[:10] if line else None, "lines": len(po["order_line"])}
        intended = {"state": "draft", "vendor": action["vendor"], "product": product[0]["id"], "quantity": action["quantity"],
                    "unit_price": action["unit_price"], "date": action["expected_date"], "lines": 1}
        return {"ok": got == intended, "intended": intended, "found": got, "created": po["name"]}

    # Takes a change_promised_date action; returns the comparison after changing the sales order's promised date.
    def change_promised_date(self, action):
        env, tz = self.env("sales_order")
        order = self.resolve(env, action["record"])
        call(env, "sale.order", "write", ids=[order], vals={"commitment_date": to_utc(f"{action['new_date']} 09:00", tz)})
        found = get(env, "sale.order", "read", ids=[order], fields=["commitment_date"])
        got = {"date": to_local(found[0]["commitment_date"], tz)[:10]} if found and found[0]["commitment_date"] else {}
        return {"ok": got == {"date": action["new_date"]}, "intended": {"date": action["new_date"]}, "found": got}
