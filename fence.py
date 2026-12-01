"""Fence: classifies every action of the chosen combination, and the decision as a whole, with config/fence.json.

Effects count, not only the field written: a note whose effect moves a customer delivery is a customer
date change; a maintenance move past its limit is blocked whatever field it writes.
sigma0 = automatic, sigma1 = needs the listed approvals, sigma2 = blocked (never written).
"""
from datetime import date

from detect import workdays_between
from planning import as_date

LEVELS = ["sigma0", "sigma1", "sigma2"]


# Takes an action; returns its effect tags, adding those the Fence derives itself (e.g. a move past its limit).
def effects_of(action):
    effects = set(action.get("effects", []))
    if action["kind"] == "move_maintenance" and action.get("latest_start") \
            and as_date(action["new_start"]) > as_date(action["latest_start"]):
        effects.add("maintenance_beyond_limit")
    return effects


# Takes an action and the fence config; returns {level, approvers, reasons} for that action.
def classify_action(action, config):
    effects, kind = effects_of(action), action["kind"]
    owner = config["record_owners"].get(action["record"]["type"])
    blocked = config["blocked"]
    if kind in blocked["action_kinds"] or effects & set(blocked["when_effects"]):
        return {"level": blocked["level"], "approvers": [], "reasons": sorted(effects & set(blocked["when_effects"])) or [kind]}
    if kind in config["auto"]["action_kinds"] and not effects:
        return {"level": config["auto"]["level"], "approvers": [], "reasons": [f"{kind} only"]}
    approvers, reasons = {owner}, [f"changes the {owner} plan, approved by {owner}"]
    if effects & set(config["manager_approval"]["when_effects"]):
        approvers.add(config["manager_approval"]["approver"])
        reasons.append("a promised customer date changes")
    return {"level": config["department_approval"]["level"], "approvers": sorted(approvers), "reasons": reasons}


# Takes two actions; returns True if the second is the opposite of the first on the same record.
def opposite(earlier, action):
    same_record = earlier["record"].get("type") == action["record"].get("type") and \
        earlier["record"].get("reference") == action["record"].get("reference")
    if not same_record or earlier["kind"] != action["kind"]:
        return False
    if action["kind"] == "move_maintenance":
        return {earlier.get("direction"), action.get("direction")} == {"earlier", "later"}
    if action["kind"] == "change_promised_date":
        return (as_date(earlier["new_date"]) > as_date(earlier["old_date"])) != (as_date(action["new_date"]) > as_date(action["old_date"]))
    return False


# Takes the actions, the record history, today, the working weekdays and the fence config; returns the
# earlier opposite actions written on the same records within the lookback window.
def reversals(actions, history, today, workdays, config):
    lookback, found = config["reversal"]["lookback_working_days"], []
    for entry in history:
        if entry["event"] != "write" or not entry["data"].get("ok"):
            continue
        written = entry["data"]["action"]
        age = workdays_between(as_date(entry["time"]), as_date(today), workdays)
        if 0 <= age <= lookback and any(opposite(written, a) for a in actions):
            found.append({"decision_id": entry["decision_id"], "time": entry["time"], "action": written})
    return found


# Takes the mediation result, the record history, today, working weekdays and the fence config;
# returns the verdict for every action of the best combination and for the decision as a whole.
def classify_decision(mediation, history, today, workdays, config):
    best, second = mediation["best"], mediation.get("second")
    actions = [{**a, "fence": classify_action(a, config)} for a in best["actions"]]
    level = max((a["fence"]["level"] for a in actions), key=LEVELS.index, default="sigma0")
    approvers = {p for a in actions for p in a["fence"]["approvers"]}
    reasons, manager = [], config["manager_approval"]["approver"]
    if best["total"] > config["manager_approval"]["max_spend_per_decision"]:
        approvers.add(manager)
        reasons.append(f"the decision costs {best['total']}, more than {config['manager_approval']['max_spend_per_decision']}")
    if second is not None:
        gap = second["total"] - best["total"]
        if (best["total"] and gap / best["total"] < config["narrow_margin"]["max_relative_gap"]) or (not best["total"] and not gap):
            approvers.add(config["narrow_margin"]["approver"])
            reasons.append(f"narrow margin: the second-best costs {second['total']} vs {best['total']} "
                           f"(less than {config['narrow_margin']['max_relative_gap']:.0%} more)")
    earlier = reversals(best["actions"], history, today, workdays, config)
    if earlier:
        approvers.add(config["reversal"]["approver"])
        reasons += [f"reverses {e['action']['kind']} on {e['action']['record']['reference']} written by {e['decision_id']} "
                    f"on {e['time'][:10]}" for e in earlier]
    if level != "sigma2" and approvers:
        level = "sigma1"
    return {"actions": actions,
            "decision": {"level": level, "approvers": sorted(approvers), "reasons": reasons, "reversals": earlier}}
