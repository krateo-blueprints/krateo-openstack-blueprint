#!/usr/bin/env python3
"""mariadb keeps an answered commit through a crash of its node: the chart runs one server, so nothing else has the data.

usage: validate-mariadb-durable.py <repository root>

Reads conf.database of blueprints/mariadb/chart/values.yaml in the order the server reads the files, the last setting of a name
counting, and requires both options at 1. OpenStack-Helm's own values are 0 and 2; a refresh of the chart must not bring them back.
"""
import sys

import yaml

WANT = {"innodb_doublewrite": "1", "innodb_flush_log_at_trx_commit": "1"}
FILES = ("my", "00_base", "config_override", "99_force")


def effective(database):
    got = {}
    for name in FILES:
        for line in (database.get(name) or "").splitlines():
            key, _, value = line.partition("=")
            key = key.strip().replace("-", "_")
            if key in WANT:
                got[key] = value.split("#")[0].strip()
    return got


def problems(database):
    got = effective(database)
    return [f"{k} is {got.get(k, 'not set')}, must be {v}" for k, v in WANT.items() if got.get(k) != v]


def selftest(database):
    base = database["00_base"]
    for k in WANT:
        for bad in (base.replace(f"{k}=1", f"{k}=0"), base.replace(f"{k}=1", f"# {k}=1")):
            assert bad != base and problems(dict(database, **{"00_base": bad})), f"self-test: a wrong {k} was not noticed"
    late = dict(database, **{"99_force": "[mysqld]\ninnodb-doublewrite = 0\n"})
    assert problems(late), "self-test: a later file that switches it off was not noticed"


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(f"{sys.argv[1]}/blueprints/mariadb/chart/values.yaml") as f:
        database = yaml.safe_load(f)["conf"]["database"]
    bad = problems(database)
    if bad:
        sys.exit("FAIL: mariadb can lose answered commits: " + "; ".join(bad))
    selftest(database)
    print("OK: mariadb writes every commit to disk and repairs half written pages; 5 wrong settings were noticed")


main()
