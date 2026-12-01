# Nexus Demo: Odoo 19 Community + JSON-2 client

This sets up one Odoo 19 Community container and one PostgreSQL 16 container. It creates a database
`odoo19` with demo data, with `mrp`, `stock`, `sale_management` and `purchase` installed. Then
`client.py` reads five storable products and their on-hand quantity through the JSON-2 API.

Requirements: Docker Desktop (or another Docker engine with `docker compose`) and Python 3.10+ with
`requests` (`python3 -m pip install requests`).

## 0. Create .env

```bash
cp .env.example .env
```

Edit `.env` and set `POSTGRES_USER` and `POSTGRES_PASSWORD` (any values). The API keys come later, in
step 3.

## 1. Start PostgreSQL and create the database (one-time)

Odoo 19 no longer loads demo data by default, so `--with-demo` is required.

```bash
docker compose up -d db
docker compose run --rm odoo odoo -d odoo19 \
  -i mrp,stock,sale_management,purchase \
  --with-demo --stop-after-init
```

This takes a few minutes. It creates the user `admin` with password `admin`.

Then install the Community maintenance app, which the scenario's maintenance job uses:

```bash
docker compose run --rm odoo odoo -d odoo19 -i maintenance --stop-after-init
```

## 2. Start Odoo

```bash
docker compose up -d
```

Open http://localhost:8069 and log in with `admin` / `admin`.

## 3. Create the API key

**Option A: web UI** (from the official docs)

1. Click the avatar in the top-right corner, then **My Preferences** (or **Preferences**).
2. Open the **Account Security** tab and click **New API Key**.
3. Confirm your password (`admin`).
4. Enter a description (e.g. `client.py`) and a duration (at most 3 months), then click
   **Generate Key**.
5. Copy the key now. Odoo displays it only once.

**Option B: command line** (generates a 30-day key for `admin` and prints it)

```bash
docker compose run --rm -T odoo odoo shell -d odoo19 --no-http <<'EOF'
from datetime import datetime, timedelta
admin = env.ref("base.user_admin")
key = env["res.users.apikeys"].with_user(admin)._generate(None, "client.py", datetime.now() + timedelta(days=30))
env.cr.commit()
print("API_KEY=" + key)
EOF
```

## 4. Configure and run the client

```bash
# edit .env and set ODOO_API_KEY to the key from step 3
python3 client.py
```

`client.py` sends `POST /json/2/product.product/search_read` with these headers:

- `Authorization: bearer <key>`
- `X-Odoo-Database: odoo19`
- `Content-Type: application/json`

The arguments go in the JSON body as named arguments (`domain`, `fields`, `limit`, `order`). JSON-2
does not accept positional arguments. It does not use XML-RPC or JSON-RPC.

## 5. Seed the supplier-delay scenario

```bash
python3 seed_scenario.py          # create it (D = today); refuses if it already exists
python3 seed_scenario.py --reset  # remove it so it can be created again
```

It creates one component (CB-100), two products (Module A and Module B), two vendors, two customers,
two confirmed sales orders, one confirmed purchase order and an English chatter note from the flow
manager. Module A and Module B use Odoo's make-to-order flow. When a sales order is confirmed, Odoo
creates the manufacturing order itself, linked to the sales order and to its delivery. If Odoo's
"Replenish on Order (MTO)" route is archived, the script unarchives it. `--reset` archives it again.
All prices, including vendor prices, use the company currency (USD in this database).

Every date is an offset from **D0, the Monday after the day the script runs**. Each date falls on
the same weekday on every run, and none falls on a weekend:

| Event | Date | Weekday |
|---|---|---|
| Planned receipt of the 100 pcs CB-100 | D0+2 | Wed |
| 60 pcs actually arrive (in the note) | D0+4 | Fri |
| Module A manufacturing starts (set by Odoo) | D0+7 | Mon |
| Module A delivery, Alfa Automation | D0+9 | Wed |
| Module B manufacturing starts (set by Odoo) | D0+9 | Wed |
| Module B delivery, Beta Industrie | D0+11 | Fri |
| Remaining 40 pcs arrive (in the note) | D0+18 | Fri |

Odoo sets each manufacturing start itself, as the delivery date minus the BoM's 2 days. The script
prints a warning if Odoo ever puts one on a weekend.

Check the current state at any time (read-only):

```bash
python3 show_scenario.py
```

Each record carries the `NEXUS-DEMO` tag, or has `NEXUS-DEMO` in its source or BoM reference field.
Manufacturing orders are found by their source field, which holds the sales order reference.
`--reset` deletes everything except the `stock.reference` link records, because Odoo 19 lets no
user group delete those.

## 6. Delay impact of any purchase order (read-only, JSON)

```bash
python3 impact.py P00015                # a purchase order with a single product
python3 impact.py P00008 FURN_8900      # several products: name the component (code or part of the name)
```

From Python: `from impact import get_delay_impact; get_delay_impact("P00015")`.

It returns one JSON object with these sections:
- **purchase order:** with its chatter notes as raw text.
- **component stock:** on hand, incoming and required.
- **demands:** every open manufacturing order that needs the component, with its linked sales order
  found through Odoo's native link.
- **alternative vendors:** each one's extra cost compared with the current vendor.
- **currency** and **today's date**.

Prices and quantities are in the component's stock unit and the company currency. The customer class
comes from contact tags named like "Class A". Errors (an unknown reference, Odoo unreachable, a bad
API key) come back as `{"error": ...}`. A purchase order with no manufacturing demand returns
`"demands": []`.

## 7. Department views and collision detection

The scenario also creates the following:
- **The line:** the work center **Assembly Line 1** (Mon–Fri, 8 h/day, one order at a time, 2 working
  days per order). Module A and Module B are built on it.
- **The maintenance job:** a 2-day preventive job on the line's main drive, from D0+21 to D0+22, with
  a technician's note.
- **Revised arrivals:** `revised_arrivals.json`, the supplier's real dates as data (60 pcs on D0+4,
  40 pcs on D0+18).

Odoo Community 19 can't link equipment to a work center: `mrp_maintenance` isn't in this image. So
`line_equipment.json` links them by name.

```bash
python3 setup_users.py                     # 3 API-only users + their keys in .env (never printed)
python3 views/purchasing.py P00018         # purchasing view (impact.py), purchasing key only
python3 views/production.py                # orders on Assembly Line 1, production key only
python3 views/maintenance.py               # maintenance jobs on the line, maintenance key only
python3 detect.py                          # conflict notice from the 3 views + revised_arrivals.json
python3 -m unittest tests.test_access tests.test_detect -v
```

Users and groups:
- **`nexus-demo-purchasing`:** Purchase User + Inventory User.
- **`nexus-demo-production`:** Manufacturing User.
- **`nexus-demo-maintenance`:** Equipment Manager.

`python3 setup_users.py --remove` revokes the keys and archives the users.

Each view reads through the read-only guard with a list of the models it may read. Odoo also keeps
the departments apart: the maintenance user gets a 403 on purchase orders. The purchasing user may
read maintenance requests in principle, but Odoo's record rules show it none, because it doesn't own
or follow any.

`detect.py` makes no decisions. It works in the line's working days:
- **Start dates:** components can be used from the working day after they arrive. Supply goes to the
  orders in the order of their planned start, and the line runs one order at a time.
- **What it reports:** each order's new slot, how late it is against its delivery date, overlaps with
  maintenance jobs, and the gaps between Odoo's expected arrivals and the revised ones.

## 8. NEXUS decisions: offers, mediator, Fence, apply

```bash
python3 nexus.py run                                  # detect -> offers -> mediator -> Fence; posts only sigma0 notes
python3 nexus.py approve <decision_id> --as manager   # roles: purchasing, production, maintenance, manager
python3 nexus.py apply <decision_id>                  # writes sigma0 + fully approved actions, never sigma2
python3 -m unittest tests.test_nexus -v               # Part 6 tests, in memory (no Odoo)
```

Rules live in `config/`, and code reads them from there:
- **`costs.json`:** lateness per working day by customer class, replanning cost, maintenance move costs.
- **`fence.json`:** the sigma0/1/2 rules, the narrow margin, reversals, the noise threshold, and who owns
  which record.
- **`maintenance_constraints.json`:** what each maintenance job allows, matched by title.

Every step goes to `decisions/record.jsonl`. The file is append-only.

What each file does:
- **`agents/`:** one file per department. Each agent turns its own view, plus the collision entries that
  name it, into offers.
- **`mediator.py`:** ranks every combination of one offer per department. It sees only the offers.
- **`planning.py`:** the line simulation the mediator and the production agent share.
- **`fence.py`:** classifies each action and the decision as a whole.
- **`writers.py`:** the only place that writes to Odoo. It uses the owning department's key and reads
  every write back to verify it.

If a write doesn't match what was intended, `apply` stops that decision and marks it partially applied.
There is no rollback. `docs/HOW_IT_WORKS.md` follows one decision from start to end.

## Stop / reset

```bash
docker compose down        # stop, keep data
docker compose down -v     # stop and delete the database and filestore
```

Reference: https://www.odoo.com/documentation/19.0/developer/reference/external_api.html
