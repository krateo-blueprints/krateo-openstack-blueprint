#!/usr/bin/env python3
"""Krateo blueprint addition (#640): creates the backup claim and starts the first backup, without waiting for either.

A claim in the Helm release keeps the Mariadb object not ready until it is bound, and Helm waits for a hook Job. Both would let
a claim that cannot bind, a missing image or a slow backup stop the install. So the hook Job mariadb-backup-setup runs this
script, which only creates two objects and ends:

  - the claim mariadb-backup-data, if it is not there. An existing one is never deleted; only a changed size is passed on.
  - the Job mariadb-first-backup, from the CronJob mariadb-backup. One that failed is replaced, so an upgrade tries again.

It always ends with 0: a problem here must not stop the database's release either. Then the Job mariadb-first-backup is
missing, and the log says why.

Environment: NAMESPACE; CLAIM, the claim as JSON, empty with a host path.
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
CRON, FIRST = "mariadb-backup", "mariadb-first-backup"
ATTEMPTS, PAUSE = 12, 10
# No new attempt after this time. core-provider stops a hook after 15 minutes (its chart's cdc.helmTimeout) and installs again,
# without a limit, so this has to end well before. One attempt takes a minute at most: six calls of 10 seconds.
LIMIT = 300
# The first backup ends after this time if nothing else is set (jobs.mariadb_backup.activeDeadlineSeconds), so that a pod that
# never starts shows as a failed Job. Long, because a backup of an existing database can take hours.
DEADLINE = 6 * 3600


def server():
    host = os.environ["KUBERNETES_SERVICE_HOST"]
    return "https://%s:%s" % ("[%s]" % host if ":" in host else host, os.environ.get("KUBERNETES_SERVICE_PORT", "443"))


def call(method, path, body=None, content="application/json"):
    with open(ACCOUNT + "/token") as f:
        token = f.read().strip()
    request = urllib.request.Request(
        server() + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Accept": "application/json", "Content-Type": content})
    context = ssl.create_default_context(cafile=ACCOUNT + "/ca.crt")
    with urllib.request.urlopen(request, timeout=10, context=context) as answer:
        return json.load(answer)


def get(path):
    try:
        found = call("GET", path)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    if found["metadata"].get("deletionTimestamp"):
        raise RuntimeError("%s is being deleted" % path)
    return found


def ensure_claim(namespace, claim):
    base = "/api/v1/namespaces/%s/persistentvolumeclaims" % namespace
    name = claim["metadata"]["name"]
    found = get(base + "/" + name)
    if found is None:
        call("POST", base, claim)
        print("claim %s created" % name)
        return
    want = claim["spec"]["resources"]["requests"]["storage"]
    have = found["spec"]["resources"]["requests"]["storage"]
    print("claim %s is there, %s" % (name, (found.get("status") or {}).get("phase")))
    if want != have:
        try:
            call("PATCH", base + "/" + name, {"spec": {"resources": {"requests": {"storage": want}}}},
                 "application/merge-patch+json")
            print("claim %s: size %s instead of %s asked for" % (name, want, have))
        except urllib.error.HTTPError as e:
            print("WARNING: claim %s keeps its size %s, %s was refused: %s" % (name, have, want, e))


def start_first_backup(namespace):
    jobs = "/apis/batch/v1/namespaces/%s/jobs" % namespace
    cron = get("/apis/batch/v1/namespaces/%s/cronjobs/%s" % (namespace, CRON))
    if cron is None:
        raise RuntimeError("cronjob %s is not there" % CRON)
    found = get(jobs + "/" + FIRST)
    if found is not None:
        # After a quick reinstall the Job of the removed CronJob can still be there. Kubernetes deletes it with its owner, so it
        # must not pass for this install's first backup. The next attempt finds it gone.
        owners = [o.get("uid") for o in found["metadata"].get("ownerReferences") or []]
        if owners and cron["metadata"]["uid"] not in owners:
            raise RuntimeError("job %s belongs to a removed CronJob and is about to be deleted" % FIRST)
        conditions = (found.get("status") or {}).get("conditions") or []
        if not any(c.get("type") == "Failed" and c.get("status") == "True" for c in conditions):
            print("job %s is there and has not failed: left alone" % FIRST)
            return
        call("DELETE", jobs + "/" + FIRST, {"apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Background"})
        print("job %s had failed: deleted, to try again" % FIRST)
    template = cron["spec"]["jobTemplate"]
    spec = template["spec"]
    spec.setdefault("activeDeadlineSeconds", DEADLINE)
    spec["template"]["spec"]["containers"][0]["args"] = ["first"]
    call("POST", jobs, {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": FIRST,
            "namespace": namespace,
            "labels": (template.get("metadata") or {}).get("labels") or {},
            # Deleted with the CronJob. Not its controller: the CronJob would count this Job in its history and delete it.
            "ownerReferences": [{"apiVersion": "batch/v1", "kind": "CronJob", "name": CRON, "uid": cron["metadata"]["uid"]}],
        },
        "spec": spec,
    })
    print("job %s started; nothing waits for it" % FIRST)


def main():
    namespace, claim = os.environ["NAMESPACE"], os.environ.get("CLAIM")
    end = time.monotonic() + LIMIT
    for attempt in range(1, ATTEMPTS + 1):
        try:
            if claim:
                ensure_claim(namespace, json.loads(claim))
            start_first_backup(namespace)
            return
        except Exception as e:  # noqa: BLE001 - whatever it is, the install goes on
            print("attempt %d of %d: %s: %s" % (attempt, ATTEMPTS, type(e).__name__, e), flush=True)
        if attempt == ATTEMPTS or time.monotonic() >= end:
            break
        time.sleep(PAUSE)
    print("BACKUP NOT SET UP: the claim or the first backup is missing, see above. The install goes on.")


main()
sys.exit(0)
