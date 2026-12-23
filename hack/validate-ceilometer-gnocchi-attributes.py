#!/usr/bin/env python3
"""ceilometer's samples about a VM carry every attribute gnocchi requires of one.

gnocchi's resource type "instance" (made by ceilometer-upgrade) requires display_name, flavor_id and flavor_name. Two
maps in the ceilometer chart decide whether a sample has them: conf.meters names the metadata a notification sample
carries, conf.gnocchi_resources says which metadata becomes which attribute. When their names disagree gnocchi answers
400 to every sample, and no VM ever has a usage record, while every pod is Ready.

usage: validate-ceilometer-gnocchi-attributes.py [repo root]
"""
import os
import re
import sys

import yaml

REQUIRED = {"instance": ("display_name", "flavor_id", "flavor_name")}
# the notification samples whose resource is that type: how their resource_id is read from the payload
RESOURCE_ID = {"instance": "$.payload.instance_id"}


def names(expression):
    """resource_metadata.x -> [x]; resource_metadata.(a|(b.c)|d) -> [a, b.c, d]."""
    m = re.fullmatch(r"resource_metadata\.(.+)", expression or "")
    if not m:
        return []
    return [p.strip("()") for p in m.group(1).split("|")]


def problems(conf):
    out = []
    resources = {r["resource_type"]: r for r in conf["gnocchi_resources"]["resources"]}
    metrics = conf["meters"]["metric"]
    for rtype, wanted in REQUIRED.items():
        attributes = (resources.get(rtype) or {}).get("attributes") or {}
        samples = [m for m in metrics if m.get("resource_id") == RESOURCE_ID[rtype] and m["name"] in resources[rtype]["metrics"]]
        if not samples:
            out.append("%s: no notification sample is recorded on it, so this gate would check nothing" % rtype)
        for attribute in wanted:
            accepted = names(attributes.get(attribute))
            if not accepted:
                out.append("%s: gnocchi_resources maps no %s, which gnocchi requires" % (rtype, attribute))
                continue
            for sample in samples:
                if not set(accepted) & set(sample.get("metadata") or {}):
                    out.append("%s: sample %s carries none of %s for the required %s" % (rtype, sample["name"], accepted, attribute))
    return out


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    path = os.path.join(root, "blueprints", "ceilometer", "chart", "values.yaml")
    with open(path) as f:
        found = problems(yaml.safe_load(f)["conf"])
    for p in found:
        print("FAIL  " + p)
    if found:
        return 1
    print("ok    every VM sample ceilometer records carries what gnocchi requires")
    return 0


if __name__ == "__main__":
    sys.exit(main())
