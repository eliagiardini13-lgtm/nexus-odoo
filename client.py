"""Print five storable products and their on-hand quantity via Odoo 19's JSON-2 API."""
import pathlib
import sys

import requests


# Takes the path of a .env file; returns its KEY=VALUE lines as a dict.
def load_env(path=".env"):
    env = {}
    for line in pathlib.Path(path).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip("'\"")
    return env


# Takes the env dict, a model, a method and named params; returns the decoded JSON result.
def call(env, model, method, **params):
    response = requests.post(
        f"{env['ODOO_URL'].rstrip('/')}/json/2/{model}/{method}",
        headers={
            "Authorization": f"bearer {env['ODOO_API_KEY']}",
            "X-Odoo-Database": env["ODOO_DB"],
            "User-Agent": "nexus-demo " + requests.utils.default_user_agent(),
        },
        json=params,  # sent as application/json; JSON-2 only accepts named arguments
        timeout=30,
    )
    if not response.ok:
        sys.exit(f"HTTP {response.status_code}: {response.json().get('message', response.text)}")
    return response.json()


# Takes nothing; returns nothing, prints five products with their on-hand quantity.
def main():
    env = load_env()
    products = call(
        env, "product.product", "search_read",
        domain=[("is_storable", "=", True)],
        fields=["display_name", "qty_available", "uom_id"],
        limit=5,
        order="id",
    )
    for product in products:
        uom = product["uom_id"][1] if product["uom_id"] else ""
        print(f"{product['display_name']:<45} {product['qty_available']:>10.2f} {uom}")


if __name__ == "__main__":
    main()
