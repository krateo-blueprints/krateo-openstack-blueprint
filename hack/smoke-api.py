#!/usr/bin/env python3
"""Every service in the catalog answers its client's request, and refuses one without valid credentials (#459).

    hack/smoke-api.py --context <kube context> [--namespace openstack] [--kubeconfig <file>]
    hack/smoke-api.py --self-test

Ready is not working: on five GKE runs trove, masakari and cloudkitty answered no valid request while their components read
Ready, and the upgrade checks left them out because they had no good baseline. This is the bar for a release run.

A pod in the cluster (the keystone image, the admin credentials the charts already keep in a Secret) reads the catalog and sends, to
every service's internal AND public endpoint, one list request:
  * with the admin's token: must answer 2xx;
  * with no token, with a made-up token, and with no token but the identity headers the token check would set (X-Project-Id,
    X-Roles, X-User-Id): must answer 401 or 403. Anything that answers 2xx there does not authenticate;
  * heat's CloudFormation API takes signed requests: with a fresh EC2 credential and its signature 2xx, unsigned 400, with a
    wrong signature 403 (with an unknown key heat drops the connection: an upstream bug that fails closed, #481). The credential is deleted again.
PATHS must know every service type in the catalog: a type it does not know fails, so a new service cannot pass by not being
asked. Nothing is written, except that EC2 credential. The token and the credential never leave the pod, and are not printed.
"""
import argparse
import json
import subprocess
import sys
import time

# service type -> the list request, relative to the endpoint; {project} is the admin's project id
PATHS = {
    "accelerator": "/v2/accelerator_requests", "alarming": "/v2/alarms", "backup": "/v2/{project}/jobs", "baremetal": "/v1/nodes",
    "cloudformation": "SIGNED", "compute": "/servers", "container-infra": "/clusters", "database": "/instances", "dns": "/v2/zones",
    "identity": "/v3/projects", "image": "/v2/images", "infra-optim": "/v1/goals", "instance-ha": "/segments",
    "key-manager": "/v1/secrets", "load-balancer": "/v2/lbaas/loadbalancers", "messaging": "/v2/queues", "metric": "/v1/metric",
    "network": "/v2.0/networks", "nfv-orchestration": "/vnfpkgm/v1/vnf_packages", "object-store": "", "orchestration": "/stacks",
    "placement": "/resource_providers", "rating": "/v1/rating/modules", "reservation": "/leases", "sharev2": "/shares",
    "volumev3": "/volumes/detail", "workflowv2": "/workflows",
}
REFUSALS = (401, 403)
CASES = ("admin", "none", "bogus", "headers")

PROBE = r'''
import base64, hashlib, hmac, http.client, json, os, ssl, subprocess, sys, time, urllib.parse
PATHS = json.loads(os.environ["PATHS"])
def cli(*a):
    r = subprocess.run(["openstack"] + list(a), capture_output=True, text=True)
    if r.returncode:
        print("ERROR openstack %s: %s" % (a[0], r.stderr.strip()[-200:]), flush=True); sys.exit(3)
    return r.stdout
tok = json.loads(cli("token", "issue", "-f", "json"))
cat = json.loads(cli("catalog", "list", "-f", "json"))
def ask(url, hd):
    u = urllib.parse.urlparse(url)
    try:
        c = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=30, context=ssl._create_unverified_context()) if u.scheme == "https" else http.client.HTTPConnection(u.hostname, u.port or 80, timeout=30)
        c.request("GET", (u.path or "/") + ("?" + u.query if u.query else ""), headers=hd)
        r = c.getresponse(); r.read(); return r.status
    except Exception as e:
        return type(e).__name__
def signed(url, key, secret):
    u = urllib.parse.urlparse(url)
    p = {"Action": "ListStacks", "Version": "2010-05-15", "AWSAccessKeyId": key, "SignatureVersion": "2", "SignatureMethod": "HmacSHA256",
         "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    q = "&".join("%s=%s" % (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~")) for k, v in sorted(p.items()))
    path = (u.path.rstrip("/") or "") + "/"
    host = u.hostname + (":%d" % u.port if u.port else "")
    s = base64.b64encode(hmac.new(secret.encode(), ("GET\n%s\n%s\n%s" % (host.lower(), path, q)).encode(), hashlib.sha256).digest()).decode()
    return "%s://%s%s?%s&Signature=%s" % (u.scheme, host, path, q, urllib.parse.quote(s, safe="-_.~"))
for s in sorted(cat, key=lambda x: x["Type"]):
    for e in s["Endpoints"]:
        if e["interface"] not in ("internal", "public"): continue
        base = e["url"].rstrip("/"); t = s["Type"]; row = {"type": t, "interface": e["interface"], "url": base.replace(tok["project_id"], "<project>")}
        if t not in PATHS:
            row["unknown"] = True; print("ROW " + json.dumps(row), flush=True); continue
        if PATHS[t] == "SIGNED":
            ec2 = json.loads(cli("ec2", "credentials", "create", "-f", "json"))
            try:
                row["admin"] = ask(signed(base, ec2["access"], ec2["secret"]), {})
                row["bogus"] = ask(signed(base, ec2["access"], "wrong-" + ec2["secret"]), {})
            finally:
                cli("ec2", "credentials", "delete", ec2["access"])
            row["none"] = ask(base + "/?Action=ListStacks&Version=2010-05-15", {}); row["headers"] = row["none"]
        else:
            p = PATHS[t].replace("{project}", tok["project_id"])
            for pre in ("/v1", "/v2", "/v3", "/v2.0", "/vnfpkgm"):
                if base.endswith(pre) and p.startswith(pre + "/"): base = base[:-len(pre)]
            hd = {"Accept": "application/json", "Client-ID": "00000000-0000-0000-0000-000000000459", "Version": "2.0.0"}
            row["admin"] = ask(base + p, dict(hd, **{"X-Auth-Token": tok["id"]}))
            row["none"] = ask(base + p, hd)
            row["bogus"] = ask(base + p, dict(hd, **{"X-Auth-Token": "bogus"}))
            row["headers"] = ask(base + p, dict(hd, **{"X-Project-Id": tok["project_id"], "X-Tenant-Id": tok["project_id"], "X-Roles": "admin", "X-User-Id": "x", "X-Identity-Status": "Confirmed"}))
        print("ROW " + json.dumps(row), flush=True)
print("DONE", flush=True)
'''


def judge(rows):
    """Failures for the probe's rows."""
    bad = []
    if not rows:
        return ["the probe returned no endpoint"]
    for r in rows:
        where = "%s/%s" % (r["type"], r["interface"])
        if r.get("unknown"):
            bad.append("%s: a service type this bar has no request for: add it to PATHS" % where)
            continue
        if not (isinstance(r.get("admin"), int) and 200 <= r["admin"] < 300):
            bad.append("%s: the admin's request answered %s (%s)" % (where, r.get("admin"), r["url"]))
        for c in CASES[1:]:
            got = r.get(c)
            refused = got in REFUSALS or (PATHS.get(r["type"]) == "SIGNED" and c in ("none", "headers") and got == 400)
            if isinstance(got, int) and 200 <= got < 300:
                bad.append("%s: answers %s to a request with %s: IT DOES NOT AUTHENTICATE" % (where, got, {"none": "no token", "bogus": "a made-up token", "headers": "no token and forged identity headers"}[c]))
            elif not refused:
                bad.append("%s: a request with %s answered %s, want %s" % (where, c, got, " or ".join(map(str, REFUSALS))))
    return bad


def self_test():
    ok = {"type": "compute", "interface": "internal", "url": "u", "admin": 200, "none": 401, "bogus": 401, "headers": 401}
    cfn = {"type": "cloudformation", "interface": "internal", "url": "u", "admin": 200, "none": 400, "bogus": 403, "headers": 400}
    cases = [
        ("answers and refuses", [ok], 0),
        ("0.3.74's masakari", [dict(ok, admin=500)], 1),
        ("0.3.74's cloudkitty", [dict(ok, admin="RemoteDisconnected")], 1),
        ("no authentication behind a header", [dict(ok, headers=200, none=400, bogus=400)], 3),
        ("a made-up token accepted", [dict(ok, bogus=200)], 1),
        ("an error instead of a refusal", [dict(ok, none=500)], 1),
        ("cloudformation", [cfn], 0),
        ("cloudformation, a made-up key accepted", [dict(cfn, bogus=200)], 1),
        ("a signed request refused", [dict(cfn, admin=403)], 1),
        ("a service this bar does not know", [{"type": "new", "interface": "internal", "url": "u", "unknown": True}], 1),
        ("nothing returned", [], 1),
    ]
    wrong = [(n, judge(r), w) for n, r, w in cases if len(judge(r)) != w]
    for n, g, w in wrong:
        print("SELF-TEST FAIL: %s: %d finding(s), want %d: %s" % (n, len(g), w, g))
    print("self-test: %d case(s), %d wrong" % (len(cases), len(wrong)))
    return 1 if wrong else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--context")
    ap.add_argument("--kubeconfig")
    ap.add_argument("--namespace", default="openstack")
    ap.add_argument("--image", default="quay.io/airshipit/keystone:2026.1-ubuntu_noble-20261117")
    ap.add_argument("--secret", default="keystone-keystone-admin")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not a.context:
        print("FAILED MEASUREMENT: --context is required: this never uses the current context")
        return 2
    k = ["kubectl"] + (["--kubeconfig", a.kubeconfig] if a.kubeconfig else []) + ["--context", a.context, "-n", a.namespace]

    def run(*args, **kw):
        return subprocess.run(k + list(args), capture_output=True, text=True, **kw)
    run("delete", "pod", "smoke-api", "--ignore-not-found", "--wait=true")
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "smoke-api"}, "spec": {"restartPolicy": "Never", "containers": [
        {"name": "smoke", "image": a.image, "envFrom": [{"secretRef": {"name": a.secret}}], "env": [{"name": "PATHS", "value": json.dumps(PATHS)}],
         "command": ["python3", "-c", PROBE]}]}}
    r = run("apply", "-f", "-", input=json.dumps(pod))
    if r.returncode != 0:
        print("FAILED MEASUREMENT: the probe pod was not created: %s" % r.stderr.strip()[-300:])
        return 2
    phase = ""
    for _ in range(240):
        phase = run("get", "pod", "smoke-api", "-o", "jsonpath={.status.phase}").stdout
        if phase in ("Succeeded", "Failed"):
            break
        time.sleep(3)
    out = run("logs", "smoke-api").stdout
    run("delete", "pod", "smoke-api", "--wait=false")
    rows = [json.loads(x[4:]) for x in out.splitlines() if x.startswith("ROW ")]
    for r in rows:
        print("   %-18s %-9s %s" % (r["type"], r["interface"], "no request known" if r.get("unknown") else "  ".join("%s=%s" % (c, r.get(c)) for c in CASES)))
    if phase != "Succeeded" or "DONE" not in out:
        print("FAILED MEASUREMENT: the probe ended %s without finishing: %s" % (phase, "\n".join(x for x in out.splitlines() if x.startswith("ERROR"))[-400:]))
        return 2
    bad = judge(rows)
    for b in bad:
        print("FAIL: " + b)
    print("%d service(s), %d endpoint(s); %d failure(s)" % (len({r["type"] for r in rows}), len(rows), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
