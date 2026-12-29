"""Krateo blueprint addition to Horizon: the reason a sign-in failed, in Horizon's log.

openstack_auth turns every Keystone error during a sign-in into one of its own exceptions and drops
the cause: plugin.base.list_domains raises "Unable to retrieve authorized domains." from inside its
`except`, so the Keystone error (a refused or dropped connection, a 401, a 5xx) survives only as the
new exception's __context__, and the WebSSO view (views.websso) logs nothing at all before it sends
the browser back to the login page. A failed sign-in left no reason anywhere.

LoggingKeystoneBackend is openstack_auth's backend with one addition: when authenticate raises, it
logs one WARNING line with the flow (websso or password), the exception and its chain of causes, and
raises the same exception unchanged. It changes no decision, retries nothing and adds no request.
Logged: exception classes and messages, which name Keystone's URL and the HTTP status. Not logged:
the token, the password or the user name; anything shaped like a token is replaced (_scrub).
"""
import logging
import re

from openstack_auth import backend as _backend
from openstack_auth import exceptions as _exceptions

LOG = logging.getLogger(__name__)

# A run of 32 or more base64url or hex characters is replaced: Fernet tokens, the segments of a JWS,
# digests. A UUID or a request ID (req-<uuid>) is kept, so the line can be matched with Keystone's log;
# host names and URLs are kept because '.' and '/' end a run.
_RUN = re.compile(r"[A-Za-z0-9_\-+=]{32,}")
_UUID = re.compile(r"(req-)?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_MAX_CHAIN = 5
_MAX_TEXT = 300


def _scrub(text):
    text = _RUN.sub(lambda m: m.group(0) if _UUID.fullmatch(m.group(0)) else "<redacted>", str(text))
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "..."


def describe(exc):
    """`Class: message <- Cause: message <- ...`, the explicit cause first, else the context."""
    parts, seen = [], set()
    while exc is not None and id(exc) not in seen and len(parts) < _MAX_CHAIN:
        seen.add(id(exc))
        parts.append("%s: %s" % (exc.__class__.__name__, _scrub(exc)))
        exc = exc.__cause__ if exc.__cause__ is not None else exc.__context__
    return " <- ".join(parts)


def _flow(kwargs):
    if kwargs.get("token"):
        return "websso"
    if kwargs.get("password") is not None or kwargs.get("username") is not None:
        return "password"
    return "other"


class LoggingKeystoneBackend(_backend.KeystoneBackend):
    def authenticate(self, request, **kwargs):
        try:
            return super().authenticate(request, **kwargs)
        except _exceptions.KeystoneAuthException as e:
            LOG.warning("sign-in failed (%s): %s", _flow(kwargs), describe(e))
            raise
