"""YAML-driven screening: flag, clear or unavailable (never missing=clear)."""
import operator
from pathlib import Path
import numpy as np
import pandas as pd
import yaml

TOLERANCE = 1e-9
OPERATORS = {"lt": lambda a, b: a < b - TOLERANCE, "le": operator.le,
             "gt": lambda a, b: a > b + TOLERANCE, "ge": operator.ge}
DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "flags.yaml"


def evaluate(signals, config_path=DEFAULT_CONFIG):
    """Evaluate AND conditions for each period, preserving missing-data status."""
    config = yaml.safe_load(Path(config_path).read_text())
    if not isinstance(config, dict) or not isinstance(config.get("rules"), list):
        raise ValueError("Flag configuration must have a list of rules.")
    results, ids = [], set()
    for rule in config["rules"]:
        if rule["id"] in ids or rule["severity"] not in ("high", "medium", "low") or not rule["conditions"]:
            raise ValueError("Rules need unique IDs, a supported severity and conditions.")
        ids.add(rule["id"])
        for test in rule["conditions"]:
            if test["metric"] not in signals or test["condition"] not in OPERATORS or not np.isfinite(test["threshold"]):
                raise ValueError(f"Invalid metric, condition or threshold in rule {rule['id']}.")
        for period, row in signals.iterrows():
            observed = {test["metric"]: row[test["metric"]] for test in rule["conditions"]}
            missing = any(pd.isna(value) or not np.isfinite(value) for value in observed.values())
            triggered = all(OPERATORS[test["condition"]](row[test["metric"]], test["threshold"]) for test in rule["conditions"]) if not missing else False
            results.append({"period": period, "rule": rule["id"], "severity": rule["severity"],
                            "status": "unavailable" if missing else "flag" if triggered else "clear",
                            "message": rule["message"],
                            "observed": "; ".join(f"{key}={value:.3f}" for key, value in observed.items())})
    return pd.DataFrame(results)
