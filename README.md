# NEXUS on Odoo

## Problem

In a factory, one department's event often breaks another department's plan, and nobody sees it in
time. A supplier ships late, so a production order can't start, so it collides with a maintenance
job booked on the same line, and a customer's order ships late. Each department sees only its own
screen in the ERP. The conflict is found late, and decided by whoever shouts first.

## What it does

NEXUS puts one software agent next to each department (purchasing, production, maintenance) on a
real ERP, Odoo 19 Community. Together they:

- **Detect** when one department's event collides with another department's plan.
- **Propose** a joint decision: every combination of the departments' options, priced and ranked.
- **Act only within explicit rules.** A Fence classifies each action as automatic (sigma0), needing
  approval (sigma1) or blocked (sigma2). Nothing is written to Odoo without its verdict.

The demo scenario: a supplier delivers 100 circuit boards in two late batches. The best decision is
to buy the missing 40 boards elsewhere for 480, because waiting would cost 550 (lateness for a
Class C customer plus replanning). The margin is under 20%, so the Fence asks a manager to approve.

## How it works

1. **Views.** Each department reads Odoo through its own API key and a read-only guard, and sees
   only its own domain.
2. **Detect.** `detect.py` simulates the line in working days and reports late orders and overlaps
   with maintenance.
3. **Offers.** Each agent in `agents/` turns its view into offers: wait or buy; an order sequence;
   keep or move the maintenance job.
4. **Mediator.** `mediator.py` sees only the offers, never the data behind them. It simulates every
   combination, drops the infeasible ones and ranks the rest by total cost.
5. **Fence.** `fence.py` applies the rules in `config/fence.json`: spend limits, narrow margins,
   reversals of recent decisions, and maintenance limits.
6. **Record and apply.** Every step is appended to `decisions/record.jsonl`. After approval,
   `nexus.py apply` writes with the owning department's key and reads every write back.

Costs, options and rules are computed by code from `config/`. No LLM decides or writes.
[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) follows one decision from start to end.

## Run it

You need Docker and Python 3.10+ with `requests`. Full setup, including the API keys, is in
[docs/SETUP.md](docs/SETUP.md). After setup:

```bash
python3 seed_scenario.py                         # create the demo scenario
python3 nexus.py run                             # detect, offer, mediate, classify
python3 nexus.py approve <decision_id> --as purchasing
python3 nexus.py approve <decision_id> --as manager
python3 nexus.py apply <decision_id>             # write approved actions to Odoo
python3 -m unittest tests.test_nexus             # tests without Odoo
python3 seed_scenario.py --reset                 # remove the scenario
```

## Limits

- **Small scope:** three departments, one production line and one scenario. Customer class and
  delivery dates come from the sales orders.
- **Exhaustive search:** the mediator tries every combination. That is fine for tens of
  combinations, not for thousands.
- **Simple line model:** one order at a time, whole working days, and pieces usable from the day
  after they arrive.
- **One expected date per purchase order line in Odoo:** split arrivals can't be written, so NEXUS
  posts a note asking purchasing to update them by hand.
- **No rollback:** if a write doesn't read back as intended, `apply` stops and marks the decision
  partially applied.
- **Only notes verified live:** the RFQ, maintenance-move and delivery-date writes are covered by
  tests with a fake writer, not yet on the running Odoo.
- **Community only:** Odoo Community can't link equipment to a work center, so
  `line_equipment.json` links them by name.
- **Demo only:** the department users get Odoo's standard groups, which allow more than NEXUS uses.
  `writers.py` limits what is actually written.
