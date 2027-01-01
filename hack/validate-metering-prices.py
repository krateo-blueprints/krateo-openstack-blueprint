#!/usr/bin/env python3
"""Every price rule of cloudkitty finds its measures in gnocchi, as ceilometer stores them.

    hack/validate-metering-prices.py [repo root] [--self-test]

People are billed from this chain, and each break in it is silent for the person who pays: every pod stays Ready.

  1. Every archive policy a metric of ceilometer's gnocchi_resources uses, and the default one, is in archive_policies, the only
     policies ceilometer creates. gnocchi answers 400 to a whole batch of measures that names an unknown one, so the other
     measures of the batch are lost too. openstack-helm b664a483f names ceilometer-low-rate and does not define it.
  2. Every metric in cloudkitty's metrics.yml is stored on the resource type it names, with a policy that has its
     aggregation_method, and its force_granularity is one of that policy's granularities. Left out, cloudkitty asks for 3600 s;
     gnocchi answers 400 "Granularities are missing", cloudkitty gives up the whole project for that period and tries again, and
     nothing of that project is ever priced. NOT_STORED names the metrics without measures, each with its reason.
  3. What watcher reads (READ_ELSEWHERE) has its aggregation too.

Fails when PyYAML is missing, and when a file has no policy, no stored metric or no price rule (no input is not a pass).
"""
import copy
import os
import re
import sys

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was checked")
    sys.exit(2)

NO_RATE = "libvirt gives ceilometer cumulative bytes only (no inspect_vnic_rates), so traffic has no price"
NOT_STORED = {"network.incoming.bytes.rate": NO_RATE, "network.outgoing.bytes.rate": NO_RATE}
READ_ELSEWHERE = [("watcher", "instance", "cpu", "rate:mean")]
UNITS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}


def seconds(text):
    m = re.fullmatch(r"(\d+)(?: (second|minute|hour|day)s?)?", str(text))
    return int(m.group(1)) * UNITS[m.group(2) or "second"] if m else None


def stored(resources, default):
    """{(resource type, metric): policy name}, as ceilometer's publisher reads the file: no policy means the default one."""
    out = {}
    for r in resources:
        metrics = r.get("metrics") or {}
        for name in metrics:
            extra = metrics[name] if isinstance(metrics, dict) else None
            out[(r["resource_type"], name)] = (extra or {}).get("archive_policy_name") or default
    return out


def problems(gnocchi, metrics):
    policies = {p["name"]: p for p in gnocchi.get("archive_policies") or []}
    default = gnocchi.get("archive_policy_default") or "ceilometer-low"
    where = stored(gnocchi.get("resources") or [], default)
    if not policies or not where or not metrics:
        return ["nothing to check: %d archive policies, %d stored metrics, %d price rules" % (len(policies), len(where), len(metrics or {}))]
    out = ["metric %s of %s uses the archive policy %s, which ceilometer does not create" % (m, t, p)
           for (t, m), p in sorted(where.items()) if p not in policies]
    if default not in policies:
        out.append("the default archive policy %s is not defined" % default)

    def methods(key):
        return (policies.get(where[key]) or {}).get("aggregation_methods") or []

    for reader, rtype, metric, method in READ_ELSEWHERE:
        if (rtype, metric) not in where or method not in methods((rtype, metric)):
            out.append("%s reads %s of %s with %s, which is not stored" % (reader, metric, rtype, method))
    for name, rules in sorted(metrics.items()):
        metric = name.split("@#")[0]
        for rule in rules if isinstance(rules, list) else [rules]:
            args = rule.get("extra_args") or {}
            key = (args.get("resource_type"), metric)
            if metric in NOT_STORED:
                if key in where:
                    out.append("%s is stored now: take it out of NOT_STORED" % metric)
                continue
            if key not in where:
                out.append("price rule %s: ceilometer stores no such metric on %s" % (name, key[0]))
                continue
            policy = policies.get(where[key]) or {}
            if args.get("aggregation_method", "max") not in methods(key):
                out.append("price rule %s reads %s, its policy %s has %s" % (name, args.get("aggregation_method", "max"), where[key], methods(key)))
            have = [seconds(d.get("granularity")) for d in policy.get("definition") or []]
            want = args.get("force_granularity", 3600)
            if want not in have:
                out.append("price rule %s asks for a granularity of %s s, its policy %s has %s" % (name, want, where[key], have))
    return out


def self_test(gnocchi, metrics):
    """Each planted fault, in a copy of the real files, must be found; the files as they are must pass."""
    def without_policy(g, _m):
        g["archive_policies"] = [p for p in g["archive_policies"] if p["name"] != "ceilometer-low-rate"]

    def no_rate(g, _m):
        for p in g["archive_policies"]:
            p["aggregation_methods"] = ["mean"]

    def no_granularity(_g, m):
        del m["cpu"]["extra_args"]["force_granularity"]

    def other_granularity(g, _m):
        for p in g["archive_policies"]:
            p["definition"] = [{"granularity": "1 minute", "timespan": "30 days"}]

    def not_stored(g, _m):
        for r in g["resources"]:
            if r["resource_type"] == "volume":
                del r["metrics"]["volume.size"]

    def other_type(_g, m):
        m["image.size"]["extra_args"]["resource_type"] = "instance"

    def other_method(_g, m):
        m["ip.floating"]["extra_args"]["aggregation_method"] = "max"

    def unknown_default(g, _m):
        g["archive_policy_default"] = "low"

    def empty(_g, m):
        m.clear()

    cases = [(without_policy, "does not create"), (no_rate, "watcher reads cpu"), (no_granularity, "price rule cpu asks for a granularity of 3600"),
             (other_granularity, "price rule cpu asks"), (not_stored, "price rule volume.size"), (other_type, "price rule image.size"),
             (other_method, "price rule ip.floating reads max"), (unknown_default, "default archive policy low"), (empty, "nothing to check")]
    wrong = ["the files as they are: %s" % p for p in problems(gnocchi, metrics)]
    for plant, want in cases:
        g, m = copy.deepcopy(gnocchi), copy.deepcopy(metrics)
        plant(g, m)
        found = problems(g, m)
        if not any(want in f for f in found):
            wrong.append("%s: no finding with %r, got %s" % (plant.__name__, want, found))
    for w in wrong:
        print("SELF-TEST FAIL: " + w)
    print("self-test: %d planted fault(s), %d problem(s)" % (len(cases), len(wrong)))
    return 1 if wrong else 0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]

    def conf(chart):
        with open(os.path.join(args[0] if args else ".", "blueprints", chart, "chart", "values.yaml")) as f:
            return yaml.safe_load(f)["conf"]

    gnocchi = conf("ceilometer")["gnocchi_resources"]
    metrics = yaml.safe_load(conf("cloudkitty")["processor_metrics"])["metrics"]
    if "--self-test" in sys.argv:
        return self_test(gnocchi, metrics)
    found = problems(gnocchi, metrics)
    for p in found:
        print("FAIL  " + p)
    if not found:
        print("ok    %d price rule(s) find their measures; without a price: %s" % (len(metrics) - len(NOT_STORED), ", ".join(sorted(NOT_STORED))))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
