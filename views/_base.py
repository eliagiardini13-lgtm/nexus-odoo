"""Shared helpers for the department views: each view gets an env with only its own key and domain."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from client import load_env  # noqa: E402


# Takes a role ("purchasing", "production", "maintenance") and the models it may read; returns an env
# holding only that role's API key, with the model allowlist the read-only guard enforces.
def department_env(role, models):
    full = load_env(ROOT / ".env")
    key = full.get(f"ODOO_API_KEY_{role.upper()}")
    if not key:
        raise RuntimeError(f"No ODOO_API_KEY_{role.upper()} in .env; run setup_users.py")
    return {"ODOO_URL": full["ODOO_URL"], "ODOO_DB": full["ODOO_DB"], "ODOO_API_KEY": key,
            "allowed_models": frozenset(models)}


# Takes nothing; returns the line-to-equipment links from line_equipment.json.
def line_config():
    return json.loads((ROOT / "line_equipment.json").read_text())["lines"]


# Takes a function and its arguments; returns its result, or {"error": ...} instead of raising or exiting.
def safely(function, *args):
    try:
        return function(*args)
    except SystemExit as error:  # client.call exits on HTTP errors
        return {"error": str(error.code)}
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


# Takes a dict; returns nothing, prints it as indented JSON.
def show(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))
