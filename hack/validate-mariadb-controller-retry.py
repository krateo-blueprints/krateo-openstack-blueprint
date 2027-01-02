#!/usr/bin/env python3
"""mariadb-controller survives a Kubernetes API that is briefly away, and does not hide a lasting failure (#563).

usage: validate-mariadb-controller-retry.py <repository root>

Runs the chart's own script (templates/bin/_mariadb_controller.py.tpl holds no template action) with stand-ins for pykube and
requests that carry the real class tree of pykube-ng 23.6.0: HTTPError and ObjectDoesNotExist are KubernetesErrors, a timeout
is a requests RequestException. Time does not pass: each sleep of the loop is counted.
"""
import io
import json
import logging
import os
import re
import sys
import tempfile
import time
import types

SCRIPT = "blueprints/mariadb/chart/templates/bin/_mariadb_controller.py.tpl"
MAX = 4
LABEL = "statefulset.kubernetes.io/pod-name"
SELECTOR = {"application": "mariadb", "component": "server", "release_group": "gate"}


class End(Exception):
    """The script asked for more passes than the case has."""


def modules():
    rq = types.ModuleType("requests")
    rq.exceptions = types.SimpleNamespace(RequestException=type("RequestException", (IOError,), {}))
    rq.exceptions.ConnectTimeout = type("ConnectTimeout", (rq.exceptions.RequestException,), {})
    pk = types.ModuleType("pykube")
    base = type("KubernetesError", (Exception,), {})
    http = type("HTTPError", (type("PyKubeError", (base,), {}),), {})
    pk.exceptions = types.SimpleNamespace(KubernetesError=base, HTTPError=http)
    return rq, pk


def run(source, make_plan):
    """One entry of the plan per pass: None (a ready pod), "none" (no pod), "primary 1" (two ready pods, the
    master Service already on the second), "primary 1 not ready" (the same, the second not ready), "right" (the Service is
    as the controller would write it), "old label" (right, but with a label the chart no longer gives), or an exception.
    Returns what the controller did."""
    rq, pk = modules()
    plan, seen = list(make_plan(rq, pk)), {"passes": 0, "links": 0, "beats": 0, "linked": [], "was": {}}

    class Pod:
        name, ready, metadata = "mariadb-server-0", True, {}

        def reload(self):
            pass

    class Service:
        obj = {"spec": {"selector": {}}}

        def reload(self):
            pass

        def patch(self, body):
            seen["links"] += 1
            seen["linked"].append(body["spec"]["selector"][LABEL])
            seen["last"] = body["spec"]["selector"]
            Service.obj = body

    class Query:
        def __init__(self, kind):
            self.kind = kind

        def filter(self, **_):
            return self

        def get(self, **_):
            Service.obj = {"spec": {"selector": dict(seen["was"])}}
            return Service()

        def iterator(self):
            step = plan[seen["passes"]]
            seen["passes"] += 1
            if isinstance(step, BaseException):
                raise step
            if step in ("primary 1", "primary 1 not ready"):
                seen["was"] = {LABEL: "mariadb-server-1"}
                second = Pod()
                second.name, second.ready = "mariadb-server-1", step == "primary 1"
                return iter([Pod(), second])
            if step in ("right", "old label"):
                seen["was"] = dict(SELECTOR, **{LABEL: "mariadb-server-0"})
                if step == "old label":
                    seen["was"]["old"] = "label"
            return iter([] if step == "none" else [Pod()])

    def kind(name):
        return type(name, (), {"objects": staticmethod(lambda api: Query(name))})

    pk.Pod, pk.Service = kind("Pod"), kind("Service")
    pk.HTTPClient = lambda config, timeout: object()
    pk.KubeConfig = types.SimpleNamespace(from_env=lambda: types.SimpleNamespace(current_context="stand-in"))

    with tempfile.TemporaryDirectory() as d:
        beat = os.path.join(d, "beat")

        def sleep(_):
            if os.path.exists(beat):
                seen["beats"] += 1
                os.unlink(beat)
            if seen["passes"] >= len(plan):
                raise End()

        env = {"MARIADB_CONTROLLER_HEARTBEAT": beat, "MARIADB_CONTROLLER_MAX_FAILED_PASSES": str(MAX),
               "MARIADB_MASTER_SERVICE_SELECTOR": json.dumps(SELECTOR)}
        kept = {m: sys.modules.get(m) for m in ("pykube", "requests")}
        kept_env, out, real_sleep = dict(os.environ), sys.stdout, time.sleep
        sys.modules.update({"pykube": pk, "requests": rq})
        os.environ.update(env)
        sys.stdout, time.sleep = io.StringIO(), sleep
        for h in list(logging.root.handlers):
            logging.root.removeHandler(h)
        try:
            exec(compile(source, SCRIPT, "exec"), {"__name__": "controller"})
            end = "returned"
        except End:
            end = "running"
        except SystemExit as e:
            end = "exit %s" % e.code
        except Exception as e:  # noqa: BLE001 - the case names the error it wants
            end = type(e).__name__
        finally:
            seen["log"], sys.stdout, time.sleep = sys.stdout.getvalue(), out, real_sleep
            os.environ.clear()
            os.environ.update(kept_env)
            for m, was in kept.items():
                if was is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = was
    return end, seen


def cases(source):
    def timeout(rq):
        return rq.exceptions.ConnectTimeout("timed out")

    def refused(pk):
        return pk.exceptions.HTTPError("the server is currently unable to handle the request")

    table = [
        ("a ready pod is linked on every pass", lambda rq, pk: [None] * 3, "running", 3, 3),
        ("no pod is a completed pass", lambda rq, pk: ["none"] * 2, "running", 0, 2),
        ("a primary that is ready stays the primary", lambda rq, pk: ["primary 1"], "running", 1, 1),
        ("a primary that is not ready is left", lambda rq, pk: ["primary 1 not ready"], "running", 1, 1),
        ("a Service that is right is not written", lambda rq, pk: ["right"] * 3, "running", 0, 3),
        ("a label the chart dropped is removed", lambda rq, pk: ["old label"], "running", 1, 1),
        ("two timeouts, then the API answers", lambda rq, pk: [None, timeout(rq), timeout(rq), None], "running", 2, 2),
        ("an answer 503 is tried again", lambda rq, pk: [refused(pk), None], "running", 1, 1),
        ("a lasting failure ends the controller", lambda rq, pk: [timeout(rq)] * (MAX + 2), "exit 1", 0, 0),
        ("only failures in a row count", lambda rq, pk: ([timeout(rq)] * (MAX - 1) + [None]) * 3, "running", 3, 3),
        ("another error is not hidden", lambda rq, pk: [None, ValueError("a fault of the script")], "ValueError", 1, 1),
    ]
    bad = []
    for name, plan, end, links, beats in table:
        got_end, seen = run(source, plan)
        got = (got_end, seen["links"], seen["beats"])
        if got != (end, links, beats):
            bad.append("%s: got %s, %d links, %d heartbeats; want %s, %d, %d" % ((name,) + got + (end, links, beats)))
        if name.startswith("a lasting") and seen["passes"] != MAX:
            bad.append("%s: ended after %d passes, want %d" % (name, seen["passes"], MAX))
        want = "mariadb-server-1" if name.startswith("a primary that is ready") else "mariadb-server-0"
        if set(seen["linked"]) - {want}:
            bad.append("%s: the master Service went to %s" % (name, seen["linked"]))
        if name.startswith("a label") and seen.get("last", {}).get("old", "kept") is not None:
            bad.append("%s: the patch is %s" % (name, seen.get("last")))
        if name.startswith("two timeouts") and seen["log"].count("Pass failed") != 2:
            bad.append("%s: a failed pass is not logged" % name)
    return bad, len(table)


def main():
    root = sys.argv[1] if len(sys.argv) == 2 else sys.exit(__doc__)
    source = open(os.path.join(root, SCRIPT)).read()
    if "{{" in source:
        sys.exit("FAIL: %s holds a template action: this gate runs it unrendered" % SCRIPT)
    bad, n = cases(source)
    # The gate must be able to fail: the script as it was before #563 (no except) has to be refused.
    old, count = re.subn(r"except \(\n.*?\) as e:", "except End as e:", source, flags=re.S)
    if count != 1:
        sys.exit("FAIL: the handler was not found, so the counter-check cannot run")
    if not cases("class End(Exception): pass\n" + old)[0]:
        bad.append("counter-check: a controller without the handler passes too")
    # Nor may it accept a controller that always takes the first ready server.
    first, count = re.subn(r"link_master_service\(next\(.*\)\)", "link_master_service(ready[0])", source)
    if count != 1:
        sys.exit("FAIL: the choice of the primary was not found, so the counter-check cannot run")
    if not any("stays the primary" in b for b in cases(first)[0]):
        bad.append("counter-check: a controller that always takes the first ready server passes too")
    for b in bad:
        print("FAIL: " + b)
    if bad:
        sys.exit(1)
    print("OK: mariadb-controller: %d cases, and the script without its handler is refused" % n)


main()
