"""Create the three NEXUS-DEMO department users and put their API keys in .env (keys are never printed).

Usage:  python3 setup_users.py          create missing users, (re)generate their keys into .env
        python3 setup_users.py --remove revoke their keys, archive the users, remove the keys from .env

Users are API-only bots (no password). Groups are the narrowest that let each view work:
  purchasing   Purchase / User + Inventory / User (reads purchase orders, manufacturing and sales orders)
  production   Manufacturing / User (reads manufacturing, work centers and sales orders)
  maintenance  Maintenance / Equipment Manager (a plain internal user only sees jobs it owns or follows)
Keys are generated with `odoo shell` (Odoo has no API to create a key for another user) and last 30 days.
"""
import argparse
import pathlib
import re
import subprocess
import sys

from client import call, load_env

HERE = pathlib.Path(__file__).parent
ENV_FILE = HERE / ".env"
ROLES = {
    "purchasing": ["base.group_user", "purchase.group_purchase_user", "stock.group_stock_user"],
    "production": ["base.group_user", "mrp.group_mrp_user"],
    "maintenance": ["base.group_user", "maintenance.group_equipment_manager"],
}


# Takes a role name; returns the login of its bot user.
def login(role):
    return f"nexus-demo-{role}"


# Takes env and "module.xml_id"; returns the database id of that group.
def group_id(env, xmlid):
    module, name = xmlid.split(".")
    rows = call(env, "ir.model.data", "search_read", domain=[("module", "=", module), ("name", "=", name)],
                fields=["res_id"])
    if not rows:
        sys.exit(f"Group {xmlid} not found")
    return rows[0]["res_id"]


# Takes env and a role; returns the id of its user, creating it (or re-enabling and resetting its groups).
def ensure_user(env, role):
    groups = [group_id(env, g) for g in ROLES[role]]
    found = call(env, "res.users", "search", domain=[("login", "=", login(role))], context={"active_test": False})
    tz = call(env, "res.users", "context_get").get("tz")  # same time zone as the admin, so dates agree
    values = {"name": f"NEXUS-DEMO {role.capitalize()}", "group_ids": [(6, 0, groups)], "active": True, "tz": tz}
    if found:
        call(env, "res.users", "write", ids=found, vals=values)
        return found[0]
    return call(env, "res.users", "create", vals_list=[{**values, "login": login(role)}])[0]


# Takes a Python snippet; returns the stdout of running it in `odoo shell` on the database from .env.
def odoo_shell(env, code):
    command = ["docker", "compose", "run", "--rm", "-T", "odoo", "odoo", "shell", "-d", env["ODOO_DB"],
               "--no-http", "--log-level=warn"]
    done = subprocess.run(command, input=code, capture_output=True, text=True, cwd=HERE)
    if done.returncode:
        sys.exit("odoo shell failed: " + done.stderr.strip().splitlines()[-1] if done.stderr else "odoo shell failed")
    return done.stdout


# Takes env and {role: user id}; returns {role: new key}, revoking the users' previous NEXUS-DEMO keys first.
def generate_keys(env, users):
    code = "from datetime import datetime, timedelta\n"
    for role, uid in users.items():
        code += (f"u = env['res.users'].browse({uid})\n"
                 f"env['res.users.apikeys'].sudo().search([('user_id', '=', u.id), ('name', '=', 'NEXUS-DEMO')]).unlink()\n"
                 f"print('KEY_{role}=' + env['res.users.apikeys'].with_user(u).sudo()._generate("
                 f"None, 'NEXUS-DEMO', datetime.now() + timedelta(days=30)))\n")
    output = odoo_shell(env, code + "env.cr.commit()\n")
    keys = dict(re.findall(r"^KEY_(\w+)=(\w+)$", output, re.MULTILINE))
    if set(keys) != set(users):
        sys.exit("Could not generate all keys.")
    return keys


# Takes {role: key or None}; returns nothing, writes (or with None removes) ODOO_API_KEY_<ROLE> lines in .env.
def update_env_file(keys):
    lines = [l for l in ENV_FILE.read_text().splitlines()
             if not any(l.startswith(f"ODOO_API_KEY_{role.upper()}=") for role in keys)]
    lines += [f"ODOO_API_KEY_{role.upper()}={key}" for role, key in keys.items() if key]
    ENV_FILE.write_text("\n".join(lines) + "\n")
    ENV_FILE.chmod(0o600)


# Takes env; returns nothing, revokes the department keys, archives the users and cleans .env.
def remove(env):
    users = {role: call(env, "res.users", "search", domain=[("login", "=", login(role))]) for role in ROLES}
    ids = [i for found in users.values() for i in found]
    if ids:
        odoo_shell(env, f"env['res.users.apikeys'].sudo().search([('user_id', 'in', {ids})]).unlink()\nenv.cr.commit()\n")
        call(env, "res.users", "write", ids=ids, vals={"active": False})
    update_env_file({role: None for role in ROLES})
    print(f"Revoked keys and archived {len(ids)} user(s); removed their keys from .env.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--remove", action="store_true", help="revoke keys and archive the department users")
    admin = load_env()
    if parser.parse_args().remove:
        remove(admin)
    else:
        users = {role: ensure_user(admin, role) for role in ROLES}
        update_env_file(generate_keys(admin, users))
        for role, uid in users.items():
            print(f"  {role:<12} user {login(role)} (id {uid}), groups {', '.join(ROLES[role])}; key written to .env")
