# NEXUS on Odoo

Department agents on a real ERP: they detect when one department's
event collides with another department's plan, propose a joint
decision, and act only within explicit rules.

## Rules that never change
- Odoo-specific code lives only in client.py and the adapter files.
  Everything else uses neutral field names.
- Reads go through the read-only guard. No write reaches Odoo without
  a Fence verdict. The only exception is seed_scenario.py.
- Each department agent sees only its own domain. The mediator
  receives offers, never the data behind them.
- Costs, options and rules are computed by code. An LLM may read
  messages, propose actions and explain. It never decides or writes.
- Amounts use the company currency. Scenario dates are offsets from
  D0, the Monday after the run day.

## Departments in version 1
Purchasing, production, maintenance. Customer class and delivery date
come from the sales orders and weigh the cost of lateness.

## How to work
Small functions, one comment each saying what it takes and returns.
Check model and field names on the running instance, do not guess.
Do not refactor what was not asked. Report briefly.
