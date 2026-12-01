# How one NEXUS decision works

This follows decision `D-20261112-182258-780` on the seeded scenario. The run was on Thu 12 Nov 2026,
so D0 is Mon 16 Nov. The supplier will deliver purchase order P00019 (100 × CB-100) late: 60 pcs on
Fri 20 Nov and 40 pcs on Fri 4 Dec, not all 100 on Wed 18 Nov.

## The path, step by step

1. **Read the three departments.** `detect.py` → `gather()` calls
   `views/purchasing.py` → `purchasing_view()`, `views/production.py` → `production_view()` and
   `views/maintenance.py` → `maintenance_view()`. Each view uses its own API key and the read-only
   guard (`show_scenario.py` → `get()`).
   - In: a purchase order reference (P00019) and a line name (Assembly Line 1).
   - Out: three JSON views with neutral names. Purchasing: Odoo expects 100 pcs on 18 Nov; Rapid PCB
     Supply would charge 42 per piece (+12) with a 6-day lead time. Production: WH/MO/00021
     (60 × Module A, Alfa Automation, Class A, due 25 Nov) and WH/MO/00022 (40 × Module B, Beta
     Industrie, Class C, due 27 Nov). Maintenance: job MR-9 on 7–8 Dec, with the technician's note.
2. **Detect the collision.** `detect.py` → `detect()`.
   - In: the three views and `revised_arrivals.json`.
   - Out: the conflict notice. The 60 pcs are 2 working days late and the 40 pcs 12. WH/MO/00022 can
     only start Mon 7 Dec, is ready Wed 9 Dec and is 8 working days late. It overlaps MR-9 on 7–8 Dec.
3. **Each department makes offers.** `nexus.py` → `plan()` gives each agent only its own view and the
   collision entries that name it.
   - `agents/purchasing.py` → `offers()`: "wait" (cost 0), or "buy 40 from Rapid PCB Supply" (cost
     40 × 12 = 480, arrives Wed 18 Nov: 6 calendar days, as Odoo counts vendor lead time).
   - `agents/production.py` → `offers()`: one sequence, 00021 then 00022. Class C may not go before
     Class A on the same scarce pieces.
   - `agents/maintenance.py` → `offers()`: keep 7–8 Dec, 16 earlier 2-day slots, and 5 later ones up
     to Mon 14 Dec. The limit is 5 working days, from `config/maintenance_constraints.json`.
4. **The mediator ranks the combinations.** `mediator.py` → `mediate()`. It never sees the views.
   - In: 2 × 1 × 22 = 44 combinations. Costs come from `config/costs.json`.
   - How: `evaluate()` simulates the line with `planning.py` → `schedule()`, the same rules as
     `detect.py`. `broken_rules()` drops 11 combinations with a line overlap.
     `discard_unnecessary()` drops 16 that move maintenance for nothing.
   - Out: 17 feasible combinations.
     - Best: buy + keep maintenance = 480.
     - Second: wait + move MR-9 to Thu 3 – Fri 4 Dec = 550 (lateness 8 days × 50 = 400, plus
       replanning 150).
     - Margin 14.6%. The two swap at an extra price of 13.75 per piece.
     - `actions_of()` lists what the best would write: a draft RFQ, plus a note on P00019 asking
       purchasing to enter the new dates by hand. Odoo keeps one expected date per order line.
5. **The Fence classifies.** `fence.py` → `classify_decision()`, with rules from `config/fence.json`.
   - The note is sigma0 (automatic). The draft RFQ is sigma1 and needs purchasing's approval.
   - The decision as a whole is sigma1 and also needs the manager: the margin is under 20%.
     `reversals()` found no earlier opposite action.
6. **Record and alert.** `nexus.py` → `record_plan()` appends notice, offers, combinations, choice and
   verdict to `decisions/record.jsonl` (`record.py` → `append()`).
   - It also posts three sigma0 alerts, one per department on its own record: P00019, WH/MO/00022 and
     MR-9.
   - `writers.py` → `OdooWriter.note()` posts each one with the owner's key and reads it back.
     All 3 were verified.
7. **Approve.** `nexus.py approve <id> --as purchasing`, then `--as manager`; `approve()` records each.
8. **Apply.** `nexus.py apply <id>` runs `apply()`. For each action, in order:
   - sigma2 is refused, and so is sigma1 still missing an approval.
   - Otherwise `write_and_check()` calls `OdooWriter.execute()`. That uses the owning department's key,
     writes, reads back and compares.
   - Here: `create_draft_rfq()` creates a draft RFQ (40 × CB-100 at 42, expected 18 Nov), and `note()`
     posts the note on P00019.
   - On any mismatch it stops and the status is "partially_applied". There is no rollback.

## Where the rules live

- **Money:** `config/costs.json`.
- **Who must approve:** `config/fence.json`. It also holds the noise threshold, reversals and record
  owners.
- **What maintenance allows:** `config/maintenance_constraints.json`.

## Reading order for a beginner

1. `CLAUDE.md`, then the README: what the project is and how to run it.
2. `client.py`, then `show_scenario.py` (`get()` is the read-only guard).
3. `seed_scenario.py`: what the scenario contains (read `seed()` and `print_date_table()`).
4. `views/_base.py`, then the three files in `views/`: what each department sees.
5. `detect.py`: the working-day helpers first, then `detect()`.
6. `config/*.json`, then `planning.py`.
7. `agents/purchasing.py`, `agents/production.py` and `agents/maintenance.py`.
8. `mediator.py`, then `fence.py`, then `record.py`.
9. `nexus.py` (`plan()` first), then `writers.py`.
10. `tests/fixtures.py` and `tests/test_nexus.py`: each rule shown on a small case.
