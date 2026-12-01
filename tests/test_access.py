"""Proves each department key stays in its own domain, in Odoo itself and in the read-only guard.

Run:  python3 -m unittest tests.test_access -v      (needs the running Odoo and setup_users.py)
"""
import unittest

from views._base import department_env
from views import maintenance, purchasing
from client import call
from show_scenario import get


# Takes a role; returns an env with only that role's key and no model allowlist (raw Odoo access rights).
def raw_env(role):
    env = department_env(role, [])
    env.pop("allowed_models")
    return env


class OdooAccessRights(unittest.TestCase):
    """What Odoo enforces by itself, without the guard."""

    def test_maintenance_key_cannot_read_purchase_orders(self):
        with self.assertRaises(SystemExit) as refused:  # client.call exits on HTTP errors
            call(raw_env("maintenance"), "purchase.order", "search_read", domain=[], fields=["name"], limit=1)
        self.assertIn("HTTP 403", str(refused.exception.code))

    def test_purchasing_key_sees_no_maintenance_jobs(self):
        # Every internal user may read maintenance requests, but Odoo's record rules only show
        # jobs the user owns, follows or is assigned to, so the purchasing user sees none.
        env = raw_env("purchasing")
        self.assertEqual(call(env, "maintenance.request", "search_read", domain=[], fields=["name"]), [])
        self.assertEqual(call(env, "maintenance.equipment", "search_read", domain=[], fields=["name"]), [])

    def test_maintenance_key_sees_maintenance_jobs(self):
        self.assertTrue(call(raw_env("maintenance"), "maintenance.request", "search_read", domain=[], fields=["name"]))


class GuardDomains(unittest.TestCase):
    """What the read-only guard enforces on top, whatever Odoo allows."""

    def test_purchasing_view_cannot_read_maintenance(self):
        env = department_env("purchasing", purchasing.MODELS)
        for model in ("maintenance.request", "maintenance.equipment"):
            with self.assertRaises(PermissionError):
                get(env, model, "search_read", domain=[], fields=["name"])

    def test_maintenance_view_cannot_read_purchases(self):
        env = department_env("maintenance", maintenance.MODELS)
        for model in ("purchase.order", "purchase.order.line", "product.supplierinfo"):
            with self.assertRaises(PermissionError):
                get(env, model, "search_read", domain=[], fields=["id"])

    def test_guard_refuses_writes(self):
        env = department_env("maintenance", maintenance.MODELS)
        with self.assertRaises(RuntimeError):
            get(env, "maintenance.request", "write", ids=[1], vals={"name": "x"})

    def test_each_view_uses_only_its_own_key(self):
        keys = {role: department_env(role, [])["ODOO_API_KEY"] for role in ("purchasing", "production", "maintenance")}
        self.assertEqual(len(set(keys.values())), 3)
        for role in keys:
            uid = call(raw_env(role), "res.users", "context_get")["uid"]
            login = call(raw_env(role), "res.users", "read", ids=[uid], fields=["login"])[0]["login"]
            self.assertEqual(login, f"nexus-demo-{role}")


if __name__ == "__main__":
    unittest.main()
