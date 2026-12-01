"""Three cases for detect.py: the seeded scenario, no supplier delay, and a delay with maintenance far away.

Run:  python3 -m unittest tests.test_detect -v     (needs the running Odoo, the seeded scenario and setup_users.py)
The views are read once from Odoo; the other cases change copies in memory only, so nothing is written.
"""
import copy
import json
import pathlib
import unittest
from datetime import date, timedelta

import detect

ROOT = pathlib.Path(__file__).resolve().parents[1]


# Takes a date string (optionally with a time) and a number of days; returns it shifted by that many days.
def shift(value, days):
    return (date.fromisoformat(value[:10]) + timedelta(days=days)).isoformat() + value[10:]


class Detect(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.revised = json.loads((ROOT / "revised_arrivals.json").read_text())
        cls.views = detect.gather(cls.revised, "Assembly Line 1")
        for view in cls.views:
            assert "error" not in view, view
        purchasing, production, _ = cls.views
        cls.d0 = date.fromisoformat(purchasing["expected_arrivals"][0]["date"]) - timedelta(days=2)  # receipt is D0+2
        cls.order_a, cls.order_b = (o["reference"] for o in production["orders"])

    # Takes an offset from D0; returns that date as an ISO string.
    def day(self, offset):
        return (self.d0 + timedelta(days=offset)).isoformat()

    # Takes a notice and an order reference; returns that order's entry in the notice.
    def order(self, notice, reference):
        return next(o for o in notice["production_orders"] if o["reference"] == reference)

    def test_seeded_scenario(self):
        notice = detect.detect(*self.views, self.revised)
        self.assertTrue(notice["conflict"])
        self.assertEqual(notice["departments_involved"], ["maintenance", "production", "purchasing"])
        self.assertEqual([(c["quantity"], c["revised_date"]) for c in notice["arrival_changes"]],
                         [(60, self.day(4)), (40, self.day(18))])
        self.assertEqual(self.order(notice, self.order_a)["days_late"], 0)
        b = self.order(notice, self.order_b)
        self.assertEqual(b["new_production_days"], [self.day(21), self.day(22)])
        self.assertEqual(b["days_late"], 8)
        overlap = [c for c in notice["collisions"] if c["kind"] == "line_overlap"]
        self.assertEqual(len(overlap), 1)
        self.assertEqual(overlap[0]["days"], [self.day(21), self.day(22)])

    def test_no_supplier_delay(self):
        on_time = {**self.revised, "arrivals": copy.deepcopy(self.views[0]["expected_arrivals"])}
        notice = detect.detect(*self.views, on_time)
        self.assertFalse(notice["conflict"])
        self.assertEqual(notice["departments_involved"], [])
        self.assertEqual(notice["arrival_changes"], [])
        self.assertEqual(notice["collisions"], [])
        self.assertTrue(all(o["days_late"] == 0 for o in notice["production_orders"]))

    def test_delay_with_maintenance_far_away(self):
        maintenance = copy.deepcopy(self.views[2])
        for job in maintenance["jobs"]:
            job["start"], job["end"] = shift(job["start"], 42), shift(job["end"], 42)  # six weeks later
        notice = detect.detect(self.views[0], self.views[1], maintenance, self.revised)
        self.assertTrue(notice["conflict"])
        self.assertEqual([c["kind"] for c in notice["collisions"]], ["late_delivery"])
        self.assertEqual(notice["departments_involved"], ["production", "purchasing"])
        self.assertEqual(self.order(notice, self.order_b)["days_late"], 8)

    def test_working_day_helpers(self):
        workdays = detect.workday_numbers(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"])
        friday = date(2026, 11, 20)
        self.assertEqual(detect.next_workday(friday, workdays), date(2026, 11, 23))
        self.assertEqual(detect.workdays_between(friday, date(2026, 11, 27), workdays), 5)
        self.assertEqual(detect.working_days_from(date(2026, 11, 21), 2, workdays), [date(2026, 11, 23), date(2026, 11, 24)])


if __name__ == "__main__":
    unittest.main()
