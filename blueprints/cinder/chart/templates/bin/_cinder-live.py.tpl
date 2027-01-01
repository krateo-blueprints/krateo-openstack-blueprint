#!/usr/bin/env python3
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
"""cinder-api's liveness: restart it when it is stuck, not when it is busy.

An attach or detach waits for cinder-volume's answer and holds a uwsgi thread until the RPC timeout (60 s). While
cinder-volume is down a few of them hold every thread, more wait in the queue, and /healthcheck gets no answer. A probe on
it alone restarts the container and loses them all. Yet such an API still works: the requests end, one after the other.

    cinder-live.py HEALTH_URL STATS_HOST:PORT LIMIT_SECONDS

uwsgi's stats say whether a thread is free. A free thread must answer. With every thread busy it is alive as long as a
request has ended within LIMIT_SECONDS. The chart passes three times the RPC timeout: an attach or detach waits for one
answer and no everyday request for more than two, so within that time one of them ends, by its timeout if nothing else.
A stuck API is therefore restarted after LIMIT_SECONDS plus the probe's failureThreshold, about 3.5 minutes by default.

Exits 0 when alive. What it does not see: single threads that hang for ever while another one still works.
"""
import os
import re
import socket
import sys
import time
import urllib.request

STATE = "/tmp/cinder-live.state"


def read_stats(address):
    """(every thread is serving a request, a text that changes when a request ends or a worker starts)"""
    host, port = address.rsplit(":", 1)
    data = b""
    with socket.create_connection((host, int(port)), timeout=1) as s:
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        while True:
            part = s.recv(65536)
            if not part:
                break
            data += part
    # Not parsed as JSON: only these keys are needed, and other text in the document may hold any byte. A quote in that
    # text is escaped, so it cannot imitate a key.
    threads = re.findall(rb'"in_request":\s*(\d+)', data)
    if not threads:
        raise ValueError("uwsgi's stats name no worker thread")
    return b"0" not in threads, b" ".join(re.findall(rb'"(?:requests|last_spawn)":\s*(\d+)', data)).decode()


def unchanged_for(mark):
    """Seconds since this mark was first seen. The file outlives the container, last_spawn in the mark does not."""
    now = time.monotonic()
    try:
        with open(STATE) as f:
            since, old = f.read().split("\n", 1)
        if old == mark and 0 <= now - float(since):
            return now - float(since)
    except (OSError, ValueError):
        pass
    with open(STATE + ".new", "w") as f:
        f.write("%f\n%s" % (now, mark))
    os.replace(STATE + ".new", STATE)
    return 0.0


def main(url, stats, limit):
    error = None
    for _ in range(2):  # a thread that was free may have been taken before it could answer: look again
        try:
            busy, mark = read_stats(stats)
        except (OSError, ValueError) as e:
            print("uwsgi's master does not answer on %s: %s" % (stats, e))
            return 1
        if busy:
            waited = unchanged_for(mark)
            if waited > float(limit):
                print("stuck: every thread is busy and no request has ended for %d s" % waited)
                return 1
            print("alive: every thread serves a request, none has ended for %d s" % waited)
            return 0
        if error:
            break
        try:
            urllib.request.urlopen(url, timeout=5).read()
            return 0
        except (OSError, ValueError) as e:
            error = e
    print("a thread is free and %s does not answer: %s" % (url, error))
    return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
