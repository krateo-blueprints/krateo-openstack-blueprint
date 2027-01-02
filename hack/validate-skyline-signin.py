#!/usr/bin/env python3
"""Skyline signs in on a platform without Neutron, and only that changes.

    python3 hack/validate-skyline-signin.py [root]

At every sign-in Skyline's API asks Neutron for its extensions, and answers 401 to the right password when Keystone's
catalog has no network service. The hook in conf.gunicorn answers "no extensions" in that one case. The divergence file
only sees that the hook's last line is there; a fault inside it passes. So this gate runs the hook, as gunicorn does, with
a stand-in for skyline_apiserver.client.utils:

- no network service: the question for extensions is answered with none, and any other question to Neutron fails as before;
- any other error of the client comes through;
- a Neutron that is in the catalog is handed on untouched, with the arguments it was asked with, and one that is away
  still fails.

It also checks that the chart writes conf.gunicorn to gunicorn.py. Planted faults in the hook's text must each be noticed.
Requires PyYAML. Nothing of Skyline is run: that the API asks through utils.neutron_client was shown by a real sign-in.
"""
import os
import sys
import threading
import types

import yaml

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
CHART = os.path.join(ROOT, "blueprints", "skyline", "chart")
MISSING = "Endpoint not found"
PLANTS = {
    "the hook never replaces the client": ("utils.neutron_client = neutron_client", "pass"),
    "no list of extensions": ('return {"extensions": []}', "return {}"),
    "every error of the client is swallowed": ('if str(e) != "Endpoint not found":', "if False:"),
    "no error is caught": ("except ValueError as e:", "except KeyError as e:"),
    "another question to Neutron is answered": ('raise ValueError("Endpoint not found")', "return lambda *a, **k: {}"),
    "the client there is gets replaced": ("return upstream(*args, **kwargs)", "upstream(*args, **kwargs); return NoNetwork()"),
}


class Away(Exception):
    pass


def hooked(source, upstream):
    """utils.neutron_client after the hook ran in a worker, with `upstream` as what Skyline had."""
    package = types.ModuleType("skyline_apiserver")
    client = types.ModuleType("skyline_apiserver.client")
    utils = types.ModuleType("skyline_apiserver.client.utils")
    utils.neutron_client, utils.SESSION = upstream, None
    package.client, client.utils = client, utils
    names = {"skyline_apiserver": package, "skyline_apiserver.client": client, "skyline_apiserver.client.utils": utils}
    before = {n: sys.modules.get(n) for n in names}
    thread = threading.Thread
    sys.modules.update(names)
    # the hook also starts the thread that reads the catalog again every minute: not part of this gate
    threading.Thread = lambda *a, **k: types.SimpleNamespace(start=lambda: None)
    try:
        conf = {}
        exec(compile(source, "gunicorn.py", "exec"), conf)
        conf["post_worker_init"](types.SimpleNamespace(log=types.SimpleNamespace(warning=lambda *a: None)))
        return utils.neutron_client
    finally:
        threading.Thread = thread
        for n, module in before.items():
            if module is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = module


def raises(call, kind, text):
    try:
        call()
    except Exception as e:
        return type(e) is kind and str(e) == text
    return False


def check(source):
    """The faults of one hook, as a list of texts."""
    fails = []

    def throwing(error):
        def upstream(*args, **kwargs):
            raise error
        return upstream

    try:
        absent = hooked(source, throwing(ValueError(MISSING)))
        try:
            got = absent("session", region="r").list_extensions()
        except Exception as e:
            got = "%s: %s" % (type(e).__name__, e)
        if got != {"extensions": []}:
            fails.append("without a network service the sign-in does not get an empty list of extensions: %s" % got)
        if not raises(lambda: absent("session").list_networks(), ValueError, MISSING):
            fails.append("without a network service another question to Neutron does not fail as before")
        for error in (ValueError("another fault"), Away("no answer")):
            if not raises(lambda: hooked(source, throwing(error))("session"), type(error), str(error)):
                fails.append("the client's %s does not come through" % type(error).__name__)

        def away():
            raise Away("no answer")

        there, asked = types.SimpleNamespace(list_extensions=away), []

        def upstream(*args, **kwargs):
            asked.append((args, kwargs))
            return there

        if hooked(source, upstream)("session", region="r") is not there or asked != [(("session",), {"region": "r"})]:
            fails.append("a Neutron that is in the catalog is not handed on as it is")
        if not raises(lambda: hooked(source, upstream)("session").list_extensions(), Away, "no answer"):
            fails.append("a Neutron that is in the catalog but away no longer fails")
    except Exception as e:
        fails.append("the hook does not run: %s: %s" % (type(e).__name__, e))
    return fails


def main():
    with open(os.path.join(CHART, "values.yaml")) as f:
        source = (yaml.safe_load(f).get("conf") or {}).get("gunicorn") or ""
    if "post_worker_init" not in source:
        raise SystemExit("FAILED MEASUREMENT: conf.gunicorn has no post_worker_init, so nothing was run")
    fails = check(source)
    with open(os.path.join(CHART, "templates", "secret-etc.yaml")) as f:
        if "gunicorn.py: {{ .Values.conf.gunicorn | b64enc }}" not in f.read():
            fails.append("templates/secret-etc.yaml no longer writes conf.gunicorn to gunicorn.py")
    for name, (old, new) in PLANTS.items():
        if source.count(old) != 1:
            fails.append("planted case %r: its text is in conf.gunicorn %d times, want once" % (name, source.count(old)))
        elif not check(source.replace(old, new)):
            fails.append("planted case not noticed: %s" % name)
    for f in fails:
        print("FAIL: " + f)
    if not fails:
        print("OK: without a network service the sign-in gets no extensions, nothing else changes; %d planted faults noticed"
              % len(PLANTS))
    return 1 if fails else 0


sys.exit(main())
