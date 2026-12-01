"""Part 6 tests: agents, mediator, Fence, record and apply, on in-memory data (no Odoo).

Run:  python3 -m unittest tests.test_nexus -v
"""
import pathlib
import tempfile
import unittest

import fence
import nexus
import record
import rules
from agents import maintenance as maintenance_agent, production as production_agent
from tests import fixtures as f


class FakeWriter:
    """Stands in for writers.OdooWriter: records calls, and can report a mismatch on chosen calls."""

    # Takes the call numbers (0-based) that should come back different from what was intended; returns nothing.
    def __init__(self, mismatch_on=()):
        self.calls, self.mismatch_on = [], set(mismatch_on)

    # Takes a cleared action; returns a fake read-back (matching unless this call is a planned mismatch).
    def execute(self, action):
        assert action.get("cleared") and action["fence"]["level"] != "sigma2"
        n = len(self.calls)
        self.calls.append(action)
        found = "archived instead of deleted" if n in self.mismatch_on else action["kind"]
        return {"ok": found == action["kind"], "intended": action["kind"], "found": found}


# Takes a list of (kind, level, approvers) and decision approvers; returns a temp record path holding that verdict.
def recorded_verdict(actions, decision_approvers=()):
    path = pathlib.Path(tempfile.mkdtemp()) / "record.jsonl"
    verdict = {"actions": [{"kind": k, "record": {"type": "purchase_order", "reference": "P1"}, "text": "x",
                            "fence": {"level": lvl, "approvers": list(app), "reasons": []}} for k, lvl, app in actions],
               "decision": {"level": "sigma1", "approvers": list(decision_approvers), "reasons": [], "reversals": []}}
    record.append("D-TEST", "fence", verdict, path)
    return path


# Takes the three views and revised arrivals; returns the plan for them with an empty record.
def plan(views):
    return nexus.plan(views[:3], views[3], [])


class Scenario(unittest.TestCase):

    def test_1_seeded_scenario(self):
        planned = plan(f.scenario())
        m, v = planned["mediation"], planned["verdict"]
        self.assertEqual(m["best"]["total"], 480)
        self.assertTrue(m["best"]["descriptions"]["purchasing"].startswith("Buy 40 CB-100 from Rapid PCB Supply"))
        self.assertEqual(m["best"]["descriptions"]["maintenance"], "Keep the planned maintenance days")
        self.assertEqual(m["second"]["total"], 550)
        self.assertTrue(m["second"]["descriptions"]["purchasing"].startswith("Wait"))
        self.assertIn("earlier", m["second"]["descriptions"]["maintenance"])
        self.assertEqual(m["second"]["costs"], {"purchasing": 0, "production": 150, "maintenance": 0, "customer_lateness": 400})
        self.assertLess(m["margin"], 0.20)
        self.assertEqual(m["swap_extra_unit_price"], 13.75)
        self.assertIn("manager", v["decision"]["approvers"])
        self.assertTrue(any("narrow margin" in r for r in v["decision"]["reasons"]))

    def test_2_alternative_at_15_flips(self):
        m = plan(f.scenario(extra=15))["mediation"]
        self.assertEqual(m["best"]["total"], 550)
        self.assertTrue(m["best"]["descriptions"]["purchasing"].startswith("Wait"))
        self.assertIn("earlier", m["best"]["descriptions"]["maintenance"])
        buy = [c for c in m["ranked"] if c["descriptions"]["purchasing"].startswith("Buy")]
        self.assertEqual(buy[0]["total"], 600)

    def test_3_no_free_earlier_slot(self):
        p, q, m, r = f.fresh(*f.scenario())
        # A 3-day job: when Module B waits, its 2 freed days (D0+9, D0+10) are too short for the job.
        m["jobs"][0]["end"] = f"{f.day(23)} 17:00"
        busy = {7, 8, 9, 10}  # Module A and Module B
        filler = {"reference": "", "customer": "Filler Customer", "customer_class": "Class A", "delivery_date": f.day(30)}
        for offset in range(-3, 19):  # every working day from Fri 13 Nov to Fri 4 Dec
            d = f.D0.toordinal() + offset
            if offset not in busy and f.date.fromordinal(d).weekday() < 5:
                o = f.order(f"WH/MO/F{offset + 10:02d}", "Filler", 1, offset, offset + 1, 0, {**filler, "reference": f"SF{offset + 10:02d}"})
                o["working_days_on_line"] = 1
                q["orders"].append(o)
        planned = nexus.plan((p, q, m), r, [])
        ranked = planned["mediation"]["ranked"]
        self.assertFalse(any(c["offers"]["maintenance"].startswith("maintenance-earlier") for c in ranked))
        latest = max(o["effects"]["jobs"][0]["days"][0] for o in planned["offers"]["maintenance"])
        self.assertLessEqual(latest, f.day(28))  # planned start D0+21 + 5 working days = D0+28
        moved = [c for c in ranked if c["offers"]["maintenance"].startswith("maintenance-later")]
        self.assertTrue(moved)  # with waiting, maintenance can only slip
        offered = [o["effects"]["jobs"][0]["days"][0] for o in planned["offers"]["maintenance"]]
        self.assertNotIn(f.day(29), offered)

    def test_4_noise_threshold(self):
        p, q, m, r = f.fresh(*f.scenario())
        r["arrivals"] = [{"quantity": 60, "date": f.day(4)}, {"quantity": 40, "date": f.day(7)}]  # 2 and 3 working days late
        planned = nexus.plan((p, q, m), r, [])
        self.assertEqual(planned["kind"], "noise")
        self.assertEqual(planned["actions"], [])
        self.assertEqual(planned["note"]["kind"], "note")

    def test_5_reversal_needs_manager(self):
        config = rules.load("fence")
        move = {"kind": "move_maintenance", "record": {"type": "maintenance_job", "reference": "MR-8", "title": f.TITLE},
                "direction": "earlier", "new_start": f"{f.day(17)} 09:00", "new_end": f"{f.day(18)} 17:00",
                "latest_start": f.day(28), "effects": ["plan_change"]}
        mediation = {"best": {"total": 100, "actions": [move]}, "second": {"total": 1000}}
        workdays = {0, 1, 2, 3, 4}
        alone = fence.classify_decision(mediation, [], f.TODAY, workdays, config)
        self.assertEqual(alone["decision"]["approvers"], ["maintenance"])
        earlier = {**move, "direction": "later", "new_start": f"{f.day(23)} 09:00"}
        history = [{"decision_id": "D-OLD", "time": "2026-11-10T09:00:00+00:00", "event": "write",
                    "data": {"index": 0, "action": earlier, "ok": True}}]
        verdict = fence.classify_decision(mediation, history, f.TODAY, workdays, config)
        self.assertIn("manager", verdict["decision"]["approvers"])
        self.assertEqual(verdict["decision"]["reversals"][0]["decision_id"], "D-OLD")
        self.assertTrue(any("reverses move_maintenance on MR-8" in r for r in verdict["decision"]["reasons"]))

    def test_6_customer_without_class(self):
        p, q, m, r = f.fresh(*f.scenario())
        q["orders"][1]["sales_order"]["customer_class"] = None
        offers = production_agent.offers(q, [c for c in nexus.detect.detect(p, q, m, r)["collisions"]
                                             if "production" in c["between"]], rules.load("costs"))
        self.assertTrue(any("Beta Industrie" in a and "no class" in a for a in offers[0]["alerts"]))
        self.assertFalse(any("WH/MO/00020" in o["effects"]["sequence"] for o in offers))
        self.assertIn("WH/MO/00020", [x["reference"] for x in offers[0]["effects"]["fixed"]])

    def test_7_apply_refuses_sigma2_and_unapproved(self):
        config = rules.load("fence")
        beyond = {"kind": "move_maintenance", "record": {"type": "maintenance_job", "reference": "MR-8"},
                  "direction": "later", "new_start": f"{f.day(30)} 09:00", "new_end": f"{f.day(31)} 17:00",
                  "latest_start": f.day(28), "effects": ["plan_change"]}
        self.assertEqual(fence.classify_action(beyond, config)["level"], "sigma2")
        path = recorded_verdict([("move_maintenance", "sigma2", []), ("create_draft_rfq", "sigma1", ["purchasing"]),
                                 ("note", "sigma0", [])])
        writer = FakeWriter()
        result = nexus.apply("D-TEST", writer, path)
        self.assertEqual([a["kind"] for a in writer.calls], ["note"])
        self.assertEqual([r["index"] for r in result["refused"]], [0, 1])
        self.assertEqual(result["status"], "partially_applied")
        record.append("D-TEST", "approval", {"role": "purchasing"}, path)
        second = nexus.apply("D-TEST", writer, path)
        self.assertEqual([a["kind"] for a in writer.calls], ["note", "create_draft_rfq"])
        self.assertEqual([r["index"] for r in second["refused"]], [0])  # sigma2 is never written

    def test_8_write_mismatch_stops_the_decision(self):
        path = recorded_verdict([("note", "sigma0", []), ("note", "sigma0", []), ("note", "sigma0", [])])
        writer = FakeWriter(mismatch_on={1})
        result = nexus.apply("D-TEST", writer, path)
        self.assertEqual(len(writer.calls), 2)  # the third action is never attempted
        self.assertEqual(result["written"], [0])
        self.assertEqual(result["stopped_at"]["index"], 1)
        self.assertEqual(result["status"], "partially_applied")
        events = [e["event"] for e in record.entries(path, "D-TEST")]
        self.assertEqual(events.count("verification"), 2)
        self.assertEqual(record.entries(path, "D-TEST")[-1]["data"]["status"], "partially_applied")

    def test_maintenance_never_offers_beyond_limit(self):
        p, q, m, r = f.scenario()
        notice = nexus.detect.detect(p, q, m, r)
        offers = maintenance_agent.offers(m, nexus.collisions_for(notice, "maintenance"),
                                          rules.load("maintenance_constraints"), rules.load("costs"))
        self.assertTrue(all(o["effects"]["jobs"][0]["days"][0] <= f.day(28) for o in offers))
        self.assertIn(f.day(28), [o["effects"]["jobs"][0]["days"][0] for o in offers])


if __name__ == "__main__":
    unittest.main()
