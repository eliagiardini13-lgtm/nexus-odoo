"""Purchasing view (read-only, purchasing key only): the delay impact of one purchase order, from impact.py.

Usage:  python3 views/purchasing.py P00017 [component]
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from views._base import department_env, safely, show  # noqa: E402
from impact import get_delay_impact  # noqa: E402

MODELS = ["purchase.order", "purchase.order.line", "product.product", "product.supplierinfo", "uom.uom",
          "res.partner", "res.partner.category", "res.users", "res.company", "res.currency", "mail.message",
          "stock.move", "mrp.production", "stock.reference", "sale.order", "sale.order.line"]


# Takes a PO reference and an optional component; returns the purchasing view as a dict (or {"error": ...}).
def purchasing_view(po_reference, component=None):
    return get_delay_impact(po_reference, component, env=department_env("purchasing", MODELS))


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        show({"error": "usage: python3 views/purchasing.py <purchase order reference> [component]"})
    else:
        show(safely(purchasing_view, *sys.argv[1:]))
