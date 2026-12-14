from pathlib import Path

import yaml


def expand_searches(cfg):
    """A search with `tiers: [{label, priority, locations}, ...]` becomes one search per tier,
    named '<name>--<label>', so one definition yields 'ideal city' and 'okay city' alerts."""
    out = []
    for s in cfg.get("searches", []) or []:
        tiers = s.get("tiers")
        if not tiers:
            out.append(s)
            continue
        for t in tiers:
            c = {k: v for k, v in s.items() if k != "tiers"}
            c.update(name=f"{s['name']}--{t['label']}", priority=t.get("priority", 3),
                     locations=t["locations"])
            out.append(c)
    cfg["searches"] = out
    return cfg


def load(path):
    return expand_searches(yaml.safe_load(Path(path).read_text()) or {})
