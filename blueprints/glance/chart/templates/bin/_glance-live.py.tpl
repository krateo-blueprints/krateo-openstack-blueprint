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
"""glance-api's liveness: restart it when it is dead, not when it is busy.

An upload holds a uwsgi thread until its last byte, so /healthcheck gets no answer while every thread serves one, and a
probe on it alone restarts the container and loses all of them. uwsgi's stats alone are no better: the master answers
them with every worker hung. So the stats only say whether a thread is free, and a free thread must answer.

    glance-live.py HEALTH_URL [STATS_HOST:PORT]     without the second argument /healthcheck alone decides

Exits 0 when alive. What it does not see: every thread busy for ever, which readiness reports, and with
several processes one that hangs while another answers.
"""
import re
import socket
import sys
import urllib.request


def all_busy(address):
    """True when uwsgi's master says that every thread of every worker is serving a request."""
    host, port = address.rsplit(":", 1)
    data = b""
    with socket.create_connection((host, int(port)), timeout=1) as s:
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        while True:
            part = s.recv(65536)
            if not part:
                break
            data += part
    # Not parsed as JSON: only this key is needed, and other text in the document may hold any byte. A quote in that
    # text is escaped, so it cannot imitate the key.
    threads = re.findall(rb'"in_request":\s*(\d+)', data)
    if not threads:
        raise ValueError("uwsgi's stats name no worker thread")
    return b"0" not in threads


def main(url, stats=None):
    error = None
    for _ in range(2):  # a thread that was free may have been taken before it could answer: look again
        try:
            if stats and all_busy(stats):
                print("alive: every thread serves a request")
                return 0
        except (OSError, ValueError) as e:
            print("uwsgi's master does not answer on %s: %s" % (stats, e))
            return 1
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
