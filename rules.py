"""Loads the rules kept as data in config/. Code reads values from here, never hard-codes them."""
import json
import pathlib

CONFIG = pathlib.Path(__file__).parent / "config"


# Takes a config name ("costs", "fence", "maintenance_constraints"); returns config/<name>.json as a dict.
def load(name):
    return json.loads((CONFIG / f"{name}.json").read_text())
