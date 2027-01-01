{{/*
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

   http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/}}
#!/usr/bin/env python3
"""Liveness of octavia-health-manager: every process it started is still there.

The health manager is one main process with two children, the heartbeat listener and the health check; the listener has a
pool of workers that write the heartbeats into the database. In 2026.2 nobody notices when one of them ends:
  - the main process waits for its children one after the other, so without the listener it goes on with the health check
    alone: amphorae are failed over for missing heartbeats, or never (octavia's master ends then, change 3de1a1aa);
  - a pool that lost a worker refuses every further heartbeat (BrokenProcessPool), until the program starts again.
Readiness does not show it either: the pool's workers hold the listener's socket too.

Only processes are looked at, never the database or the queue, so an outage of those restarts nothing. The pool starts with the
first heartbeat, all its workers at once, and never gets smaller: fewer than were seen before means it is broken.
"""
import os
import sys

PROGRAM = "octavia-health-manager"
STATE = os.getenv("HEALTH_MANAGER_LIVE_STATE", "/tmp/octavia-health-manager-live.state")
CHILDREN = 2


def dead(why):
    sys.stderr.write("not alive: %s\n" % why)
    sys.exit(1)


def processes():
    """{pid: (parent, start time)} of the program's processes in this container. A zombie has no command line.
    The pod has the host's process list, so a process counts by its mount namespace."""
    mine, found = os.readlink("/proc/self/ns/mnt"), {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.readlink("/proc/%s/ns/mnt" % pid) != mine:
                continue
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                argv = f.read().decode("utf-8", "replace").split("\0")
            with open("/proc/%s/stat" % pid) as f:
                stat = f.read().rpartition(")")[2].split()
        except OSError:
            continue
        if PROGRAM in [os.path.basename(a) for a in argv[:2]]:
            found[int(pid)] = (int(stat[1]), int(stat[19]))
    return found


def main():
    found = processes()
    if not found:
        dead("%s does not run" % PROGRAM)
    first = min(found, key=lambda p: (found[p][1], p))
    children = {p for p in found if found[p][0] == first}
    if len(children) < CHILDREN:
        dead("the listener or the health check has ended: %d of %d processes are left" % (len(children), CHILDREN))
    pool = len([p for p in found if found[p][0] in children])
    key = "%d-%d" % (first, found[first][1])
    try:
        with open(STATE) as f:
            old, _, seen = f.read().strip().partition(" ")
        seen = int(seen) if old == key else 0
    except (OSError, ValueError):
        seen = 0
    if pool < seen:
        dead("the heartbeat pool had %d workers and has %d: it takes no heartbeat any more" % (seen, pool))
    if pool > seen:
        with open(STATE, "w") as f:
            f.write("%s %d\n" % (key, pool))


if __name__ == "__main__":
    main()
