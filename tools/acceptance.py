"""Count the acceptance tracker and check local evidence references offline."""

import json
import re
from collections import Counter
from pathlib import Path

TRACKER = Path(__file__).resolve().parents[1] / "docs/PRODUCT_REQUIREMENTS.md"
GROUPS = dict(R=20, A=16, B=14, C=18, D=8, E=8, F=6, G=6, H=8, I=6, J=5, U=6, P=7, Q=10)


def audit(path=TRACKER):
    """Check bookkeeping only. A reachable report cannot prove a feature works."""
    states = {}
    headings = {}
    for line in path.read_text(encoding="utf8").splitlines():
        if not line.startswith("|") or line.startswith(("| ID |", "|---")):
            continue
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) != 6 or cells[-1] or not all(cells[1:5]):
            raise ValueError(f"Malformed acceptance row {line[:50]}")
        key, state = cells[1], cells[4]
        if not re.fullmatch(r"[A-Z]\d{2}(?:\.[a-z]+)?", key) or key in states:
            raise ValueError(f"Invalid or repeated ID {key}")
        if state in ("U", "I"):
            states[key] = state
        elif match := re.match(r"\[([PVFIU])\]\([\w-]+\.md(?:#[\w-]+)?\)(?:$| · )", state):
            states[key] = match[1]
        else:
            raise ValueError(f"Invalid status or missing evidence for {key}")
        for target in re.findall(r"\]\(([^)]+)\)", line):
            name, _, anchor = target.partition("#")
            if not re.fullmatch(r"[\w-]+\.md", name):
                continue
            if name not in headings:
                report = path.with_name(name)
                if not report.is_file():
                    raise ValueError(f"Missing report for {key} at {name}")
                headings[name] = {
                    re.sub(r"[^\w -]", "", text.lstrip("# ").lower()).replace(" ", "-")
                    for text in report.read_text(encoding="utf8").splitlines()
                    if text.startswith("#")
                }
            if anchor and anchor not in headings[name]:
                raise ValueError(f"Missing heading for {key} at {target}")
    parents = {key: state for key, state in states.items() if "." not in key}
    expected = {f"{k}{i:02}" for k, count in GROUPS.items() for i in range(1, count + 1)}
    if missing := expected - parents.keys():
        raise ValueError(f"Missing requirements {sorted(missing)}")
    for key, state in states.items():
        if "." in key:
            parent = key.partition(".")[0]
            if parent not in parents or (parents[parent] == "V" and state != "V"):
                raise ValueError(f"Check parent status for {key}")
    return {
        "requirements": len(parents),
        "subchecks": len(states) - len(parents),
        "counts": dict(Counter(parents.values())),
        "failures": [key for key, state in states.items() if state == "F"],
        "delivery": {key: state for key, state in parents.items() if key.startswith("Q")},
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
