"""NEXUS command line: detect -> department offers -> mediator -> Fence -> approvals -> writes.

Usage:  python3 nexus.py run                               propose a decision; writes only sigma0 notes
        python3 nexus.py approve <decision_id> --as <role>  role: purchasing, production, maintenance, manager
        python3 nexus.py apply <decision_id>                write sigma0 and fully approved actions, never sigma2
Every step is appended to decisions/record.jsonl.
"""
import argparse
import json
import pathlib

import detect
import fence
import mediator
import record
import rules
from agents import maintenance as maintenance_agent, production as production_agent, purchasing as purchasing_agent

ROOT = pathlib.Path(__file__).parent
ROLES = ["purchasing", "production", "maintenance", "manager"]


# Takes the conflict notice and a department; returns the collision entries that name that department.
def collisions_for(notice, department):
    return [c for c in notice["collisions"] if department in c["between"]]


# Takes the conflict notice and the fence config; returns True when it is only noise (small shifts, nothing late).
def is_noise(notice, config):
    rule = config["noise_threshold"]
    late = any(c["kind"] == "late_delivery" for c in notice["collisions"])
    small = all(abs(c.get("delay_working_days", rule["max_shift_working_days"] + 1)) <= rule["max_shift_working_days"]
                for c in notice["arrival_changes"])
    return bool(notice["arrival_changes"]) and small and not (late and rule["unless_an_order_is_late"]) \
        and not any(c["kind"] == "line_overlap" for c in notice["collisions"])


# Takes the conflict notice; returns one plain-English line about what collides.
def headline(notice):
    parts = [f"{c['quantity']} pcs {c['delay_working_days']} working days late" for c in notice["arrival_changes"]
             if "delay_working_days" in c]
    text = f"{notice['purchase_order']} {notice['component']}: " + ", ".join(parts) if parts else "no arrival change"
    for c in notice["collisions"]:
        if c["kind"] == "late_delivery":
            text += f"; {c['production_order']} ({c['customer']}, {c['customer_class']}) {c['days_late']} working days late"
        if c["kind"] == "line_overlap":
            text += f"; {c['production_order']} overlaps {c['maintenance_job']} on {', '.join(c['days'])}"
    return text


# Takes the conflict notice, the best combination's verdict and a decision id; returns sigma0 alert actions
# for each involved department, on its own record.
def alerts(notice, verdict, mediation, decision_id):
    who = ", ".join(verdict["decision"]["approvers"]) or "nobody (automatic)"
    proposal = "; ".join(d for d in mediation["best"]["descriptions"].values())
    text = f"NEXUS {decision_id}: {headline(notice)}. Proposal: {proposal}. Waiting for approval by {who}."
    pointers = {("purchase_order", notice["purchase_order"])}
    for c in notice["collisions"]:
        pointers.add(("production_order", c["production_order"]))
        if c.get("maintenance_job"):
            pointers.add(("maintenance_job", c["maintenance_job"]))
    return [{"kind": "alert", "record": {"type": t, "reference": r}, "text": text, "effects": []} for t, r in sorted(pointers)]


# Takes the three views, the revised arrivals and the record history; returns the plan (pure: no Odoo,
# no files): kind "decision", "noise", "nothing", "no_feasible" or "error".
def plan(views, revised, history):
    purchasing, production, maintenance = views
    costs, config = rules.load("costs"), rules.load("fence")
    notice = detect.detect(purchasing, production, maintenance, revised)
    if "error" in notice:
        return {"kind": "error", "error": notice["error"]}
    if is_noise(notice, config):
        return {"kind": "noise", "notice": notice, "actions": [],
                "note": {"kind": "note", "record": {"type": "purchase_order", "reference": notice["purchase_order"]},
                         "effects": [], "text": f"NEXUS: {headline(notice)}. Within the noise threshold "
                                                f"({config['noise_threshold']['max_shift_working_days']} working days) "
                                                f"and no order is late: no action."}}
    if not notice["collisions"] and not notice["arrival_changes"]:
        return {"kind": "nothing", "notice": notice, "actions": []}
    offers = {
        "purchasing": purchasing_agent.offers(purchasing, revised, collisions_for(notice, "purchasing")),
        "production": production_agent.offers(production, collisions_for(notice, "production"), costs),
        "maintenance": maintenance_agent.offers(maintenance, collisions_for(notice, "maintenance"),
                                                rules.load("maintenance_constraints"), costs),
    }
    mediation = mediator.mediate(offers, costs)
    if not mediation["best"]:
        return {"kind": "no_feasible", "notice": notice, "offers": offers, "mediation": mediation, "actions": []}
    workdays = detect.workday_numbers(notice["line_working_weekdays"])
    verdict = fence.classify_decision(mediation, history, notice["today"], workdays, config)
    return {"kind": "decision", "notice": notice, "offers": offers, "mediation": mediation, "verdict": verdict,
            "actions": verdict["actions"]}


# Takes a writer, an action, a decision id and the record path; returns the write result, recorded with its check.
def write_and_check(writer, action, decision_id, path, index=None):
    try:
        result = writer.execute({**action, "decision_id": decision_id})
    except Exception as error:  # a failed write is a mismatch too
        result = {"ok": False, "intended": action.get("text") or action["kind"], "found": f"{type(error).__name__}: {error}"}
    record.append(decision_id, "write", {"index": index, "action": action, "ok": result["ok"]}, path)
    record.append(decision_id, "verification", {"index": index, **result}, path)
    return result


# Takes a plan, a decision id, a writer (or None) and the record path; returns the sigma0 notes written now.
def record_plan(planned, decision_id, writer, path):
    for event in ("notice", "offers"):
        if planned.get(event):
            record.append(decision_id, event, planned[event], path)
    if planned.get("mediation"):
        record.append(decision_id, "combinations", {k: v for k, v in planned["mediation"].items() if k != "best"}, path)
        record.append(decision_id, "choice", planned["mediation"]["best"], path)
        record.append(decision_id, "fence", planned["verdict"], path)
    notes = [planned["note"]] if planned["kind"] == "noise" else \
        alerts(planned["notice"], planned["verdict"], planned["mediation"], decision_id) if planned["kind"] == "decision" else []
    config, written = rules.load("fence"), []
    for note in notes:
        note = {**note, "fence": fence.classify_action(note, config)}
        if note["fence"]["level"] == "sigma0" and writer:
            written.append((note, write_and_check(writer, {**note, "cleared": True}, decision_id, path, index="run-note")))
    record.append(decision_id, "status", {"status": "proposed" if planned["kind"] == "decision" else planned["kind"]}, path)
    return written


# Takes the plan, decision id and notes written; returns the short plain-English summary for the terminal.
def summary(planned, decision_id, written):
    lines = [f"NEXUS decision {decision_id}"]
    if planned["kind"] in ("error", "nothing", "noise", "no_feasible"):
        lines.append({"error": f"Error: {planned.get('error')}", "nothing": "Nothing collides. No decision needed.",
                      "noise": "Only noise: " + (planned.get("note") or {}).get("text", ""),
                      "no_feasible": "No feasible combination: every one breaks a rule (see the record)."}[planned["kind"]])
    else:
        m, v = planned["mediation"], planned["verdict"]
        lines.append(f"Conflict: {headline(planned['notice'])}.")
        lines.append(f"Offers: " + ", ".join(f"{d} {len(o)}" for d, o in planned["offers"].items())
                     + f"; {m['combinations']} combinations, {len(m['ranked'])} feasible.")
        for label, combo in (("Best", m["best"]), ("Second", m["second"])):
            if combo:
                changes = [combo["descriptions"]["purchasing"]] + \
                          [t for d, t in combo["descriptions"].items() if d != "purchasing" and not t.startswith("Keep")]
                lines.append(f"{label}: {combo['total']} total ({', '.join(f'{k} {c}' for k, c in combo['costs'].items())}). "
                             + "; ".join(changes))
        if m.get("margin") is not None:
            lines.append(f"Margin of best over second: {m['margin']:.1%}."
                         + (f" They swap at an extra price of {m['swap_extra_unit_price']} per unit." if m.get("swap_extra_unit_price") else ""))
        lines.append(f"Fence: decision {v['decision']['level']}, approval needed from: {', '.join(v['decision']['approvers']) or 'nobody'}.")
        for reason in v["decision"]["reasons"]:
            lines.append(f"  - {reason}")
        for a in v["actions"]:
            lines.append(f"  [{a['fence']['level']}] {a['kind']} on {a['record']['type']} {a['record']['reference'] or '(new)'}"
                         + (f", approver: {', '.join(a['fence']['approvers'])}" if a["fence"]["approvers"] else ""))
    if written:
        ok = sum(1 for _, r in written if r["ok"])
        lines.append(f"Notes posted now (sigma0): {ok} of {len(written)} verified.")
    if planned["kind"] == "decision":
        lines.append(f"Next: python3 nexus.py approve {decision_id} --as <role>, then python3 nexus.py apply {decision_id}")
    return "\n".join(lines)


# Takes nothing; returns nothing: runs detection, offers, mediation and the Fence on Odoo, and prints the summary.
def run(path=record.PATH):
    from writers import OdooWriter
    revised = json.loads((ROOT / "revised_arrivals.json").read_text())
    views = detect.gather(revised, "Assembly Line 1")
    decision_id = record.new_id()
    planned = plan(views, revised, record.entries(path))
    written = record_plan(planned, decision_id, OdooWriter(rules.load("fence")["record_owners"]), path)
    print(summary(planned, decision_id, written))


# Takes a decision id, a role and the record path; returns the approvals still missing after recording this one.
def approve(decision_id, role, path=record.PATH):
    entries = record.entries(path, decision_id)
    verdict = next((e["data"] for e in entries if e["event"] == "fence"), None)
    if verdict is None:
        raise SystemExit(f"No decision {decision_id} with a Fence verdict in the record.")
    if role not in ROLES:
        raise SystemExit(f"Unknown role {role!r}; use one of {', '.join(ROLES)}.")
    record.append(decision_id, "approval", {"role": role}, path)
    needed = set(verdict["decision"]["approvers"]) | {p for a in verdict["actions"] for p in a["fence"]["approvers"]}
    have = {e["data"]["role"] for e in record.entries(path, decision_id) if e["event"] == "approval"}
    return sorted(needed - have)


# Takes a decision id, a writer and the record path; returns {status, written, refused, stopped_at}.
# Writes sigma0 actions and fully approved sigma1 actions in order; never sigma2; stops at the first mismatch.
def apply(decision_id, writer, path=record.PATH):
    entries = record.entries(path, decision_id)
    verdict = next((e["data"] for e in entries if e["event"] == "fence"), None)
    if verdict is None:
        raise SystemExit(f"No decision {decision_id} with a Fence verdict in the record.")
    approvals = {e["data"]["role"] for e in entries if e["event"] == "approval"}
    done = {e["data"]["index"] for e in entries if e["event"] == "write" and e["data"]["ok"]}
    written, refused, stopped_at = [], [], None
    for index, action in enumerate(verdict["actions"]):
        if index in done:
            continue
        level = action["fence"]["level"]
        missing = sorted((set(action["fence"]["approvers"]) | set(verdict["decision"]["approvers"])) - approvals)
        if level == "sigma2":
            refused.append({"index": index, "kind": action["kind"], "why": "blocked (sigma2)"})
            continue
        if level == "sigma1" and missing:
            refused.append({"index": index, "kind": action["kind"], "why": f"waiting for approval by {', '.join(missing)}"})
            continue
        result = write_and_check(writer, {**action, "cleared": True}, decision_id, path, index)
        if not result["ok"]:
            stopped_at = {"index": index, "kind": action["kind"], "intended": result["intended"], "found": result["found"]}
            break
        written.append(index)
    complete = not refused and stopped_at is None and len(done) + len(written) == len(verdict["actions"])
    status = "applied" if complete else "partially_applied" if (written or done) else "not_applied"
    if stopped_at:
        status = "partially_applied"
    record.append(decision_id, "status", {"status": status, "written": written, "refused": refused, "stopped_at": stopped_at}, path)
    return {"status": status, "written": written, "refused": refused, "stopped_at": stopped_at}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    approve_cmd = sub.add_parser("approve")
    approve_cmd.add_argument("decision_id")
    approve_cmd.add_argument("--as", dest="role", required=True, choices=ROLES)
    apply_cmd = sub.add_parser("apply")
    apply_cmd.add_argument("decision_id")
    args = parser.parse_args()
    if args.command == "run":
        run()
    elif args.command == "approve":
        missing = approve(args.decision_id, args.role)
        print(f"Approval by {args.role} recorded for {args.decision_id}. Still needed: {', '.join(missing) or 'none'}.")
    else:
        from writers import OdooWriter
        print(json.dumps(apply(args.decision_id, OdooWriter(rules.load("fence")["record_owners"])), indent=2, default=str))
